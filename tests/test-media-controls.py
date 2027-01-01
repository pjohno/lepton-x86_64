#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""lepton-media-controls (#80): dumpsys parsing, and the MPRIS player on a private session bus."""
import importlib.machinery
import importlib.util
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / 'compat_tool/tools/lepton-media-controls'
loader = importlib.machinery.SourceFileLoader('media_controls', str(TOOL))
M = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
loader.exec_module(M)

# The shape of Android 14's `dumpsys media_session`, as SmartTube 33.07 and
# VLC 3.7.2 produced it on the v0.5.1 TV image (AMD, 2027-01-01).
DUMPSYS = textwrap.dedent('''\
    MEDIA SESSION SERVICE (dumpsys media_session)

      Media button session is {button}/{button}/1 (userId=0)
      Sessions Stack - have 2 sessions:
        org.videolan.vlc VLC/2 (userId=0)
          ownerPid=869, ownerUid=10042, userId=0
          package=org.videolan.vlc
          launchIntent=null
          active={vlc_active}
          flags=3
          rating type=0
          controller=android.media.session.ISessionController$Stub$Proxy@1
          state=PlaybackState {{state=STOPPED(1), position=0, buffered position=0, speed=1.0, updated=86465959, actions=4210508, custom actions=[], active item id=-1, error=null}}
          metadata: size=0, description=null
        org.smarttube.stable org.smarttube.stable/1 (userId=0)
          ownerPid=901, ownerUid=10043, userId=0
          package=org.smarttube.stable
          active={active}
          flags=3
          state=PlaybackState {{state={state}, position=41298, buffered position=3533, speed=1.0, updated=86641324, actions={actions}, custom actions=[], active item id=0, error=null}}
          metadata: size=7, description=Big Buck Bunny, Blender, Foundation, null
''')


def dump(state='PLAYING(3)', active='true', button='org.smarttube.stable', vlc_active='false', actions=2360191):
    return DUMPSYS.format(state=state, active=active, button=button, vlc_active=vlc_active, actions=actions)


class ParsingTests(unittest.TestCase):
    def test_sessions_and_the_media_button_package(self):
        sessions, button = M.parse_sessions(dump())
        self.assertEqual(button, 'org.smarttube.stable')
        self.assertEqual([s['package'] for s in sessions], ['org.videolan.vlc', 'org.smarttube.stable'])
        tube = sessions[1]
        self.assertEqual((tube['active'], tube['state'], tube['position'], tube['updated'], tube['speed']),
                         (True, 3, 41298, 86641324, 1.0))
        self.assertEqual((tube['title'], tube['artist']), ('Big Buck Bunny, Blender', 'Foundation'))
        self.assertEqual((sessions[0]['title'], sessions[0]['artist']), ('', ''))

    def test_the_playing_session_is_chosen(self):
        sessions, button = M.parse_sessions(dump(button='org.videolan.vlc', vlc_active='true'))
        self.assertEqual(M.choose(sessions, button)['package'], 'org.smarttube.stable')
        self.assertEqual(M.status(M.choose(sessions, button)), 'Playing')

    def test_a_paused_media_button_session_is_paused_and_nothing_active_is_stopped(self):
        sessions, button = M.parse_sessions(dump(state='PAUSED(2)'))
        self.assertEqual(M.status(M.choose(sessions, button)), 'Paused')
        # VLC paused: Android names no media button session, VLC is still the one.
        text = re.sub(r'Media button session is \S+', 'Media button session is null', dump(state='PAUSED(2)'))
        sessions, button = M.parse_sessions(text)
        self.assertEqual((button, M.choose(sessions, button)['package']), ('', 'org.smarttube.stable'))
        self.assertEqual(M.keycode_for('PlayPause', M.choose(sessions, button)), 'KEYCODE_MEDIA_PLAY')
        sessions, button = M.parse_sessions(dump(active='false'))
        self.assertIsNone(M.choose(sessions, button))
        self.assertEqual(M.status(None), 'Stopped')
        self.assertEqual(M.parse_sessions('MEDIA SESSION SERVICE (dumpsys media_session)\n'), ([], ''))

    def test_capabilities_follow_the_session_actions(self):
        sessions, button = M.parse_sessions(dump())
        self.assertEqual(M.capabilities(M.choose(sessions, button)),
                         dict(CanPlay=True, CanPause=True, CanGoNext=True, CanGoPrevious=True))
        sessions, button = M.parse_sessions(dump(actions=M.ACTION_PLAY_PAUSE))
        self.assertEqual(M.capabilities(M.choose(sessions, button)),
                         dict(CanPlay=True, CanPause=True, CanGoNext=False, CanGoPrevious=False))
        self.assertEqual(set(M.capabilities(None).values()), {False})

    def test_play_pause_becomes_pause_or_play_where_offered(self):
        def key(method, **kwargs):
            sessions, button = M.parse_sessions(dump(**kwargs))
            return M.keycode_for(method, M.choose(sessions, button))
        self.assertEqual(key('PlayPause'), 'KEYCODE_MEDIA_PAUSE')
        self.assertEqual(key('PlayPause', state='PAUSED(2)'), 'KEYCODE_MEDIA_PLAY')
        # Only the toggle offered, or nothing known: the toggle key.
        self.assertEqual(key('PlayPause', actions=M.ACTION_PLAY_PAUSE), 'KEYCODE_MEDIA_PLAY_PAUSE')
        self.assertEqual(M.keycode_for('PlayPause', None), 'KEYCODE_MEDIA_PLAY_PAUSE')
        self.assertEqual(key('Next'), 'KEYCODE_MEDIA_NEXT')

    def test_position_is_extrapolated_only_while_playing(self):
        sessions, button = M.parse_sessions(dump())
        playing = M.choose(sessions, button)
        self.assertEqual(M.position_us(playing, 86641324 + 2000), (41298 + 2000) * 1000)
        sessions, button = M.parse_sessions(dump(state='PAUSED(2)'))
        self.assertEqual(M.position_us(M.choose(sessions, button), 86641324 + 2000), 41298 * 1000)


FAKE_PODMAN = '''#!/bin/bash
# podman exec CONTAINER COMMAND...: the Android side, from files in $FAKE.
[[ "$1" == exec ]] || exit 2
[[ -e "$FAKE/gone" ]] && { echo 'Error: no container with name or ID "x" found: no such container' >&2; exit 125; }
shift 2
case "$1" in
/system/bin/dumpsys) cat "$FAKE/dumpsys" ;;
/system/bin/input)
    echo "$3" >> "$FAKE/keys"
    case "$3" in
    KEYCODE_MEDIA_PAUSE) sed -i 's/PLAYING(3)/PAUSED(2)/' "$FAKE/dumpsys" ;;
    KEYCODE_MEDIA_PLAY) sed -i 's/PAUSED(2)/PLAYING(3)/' "$FAKE/dumpsys" ;;
    KEYCODE_MEDIA_PLAY_PAUSE)
        if grep -q 'PLAYING(3)' "$FAKE/dumpsys"; then sed -i 's/PLAYING(3)/PAUSED(2)/' "$FAKE/dumpsys"
        else sed -i 's/PAUSED(2)/PLAYING(3)/' "$FAKE/dumpsys"; fi ;;
    esac ;;
*) exit 1 ;;
esac
'''


@unittest.skipUnless(shutil.which('dbus-daemon') and shutil.which('gdbus'), 'needs dbus-daemon and gdbus')
class BusTests(unittest.TestCase):
    def setUp(self):
        try:
            subprocess.run([sys.executable, '-I', '-c', 'import gi; gi.require_version("Gio", "2.0")'], check=True,
                           capture_output=True)
        except subprocess.CalledProcessError:
            self.skipTest('needs PyGObject')
        self.temp = tempfile.TemporaryDirectory()
        self.dir = Path(self.temp.name)
        (self.dir / 'dumpsys').write_text(dump())
        podman = self.dir / 'podman'
        podman.write_text(FAKE_PODMAN)
        podman.chmod(0o755)
        bus = subprocess.run(['dbus-daemon', '--session', '--fork', '--print-address=1', '--print-pid=1'],
                             capture_output=True, text=True, check=True).stdout.split()
        self.address, self.bus_pid = bus[0], int(bus[1])
        self.env = dict(os.environ, DBUS_SESSION_BUS_ADDRESS=self.address, FAKE=str(self.dir))
        self.helper = None

    def tearDown(self):
        if self.helper:
            if self.helper.poll() is None:
                self.helper.kill()
                self.helper.wait()
            self.helper.stdout.close()
        os.kill(self.bus_pid, signal.SIGTERM)
        self.temp.cleanup()

    def start(self, *extra):
        self.helper = subprocess.Popen([sys.executable, '-I', str(TOOL), 'lepton-test', '--interval', '1',
                                        '--podman', str(self.dir / 'podman'), *extra],
                                       env=self.env, stdout=subprocess.PIPE, text=True)
        self.name = f'org.mpris.MediaPlayer2.lepton.instance{self.helper.pid}'
        self.until(lambda: self.name in self.names(), 'the player name')

    def gdbus(self, *args):
        return subprocess.run(['gdbus', *args], env=self.env, capture_output=True, text=True, timeout=10).stdout

    def names(self):
        return self.gdbus('call', '--session', '--dest', 'org.freedesktop.DBus', '--object-path',
                          '/org/freedesktop/DBus', '--method', 'org.freedesktop.DBus.ListNames')

    def get(self, interface, name):
        return self.gdbus('call', '--session', '--dest', self.name, '--object-path', M.OBJECT_PATH,
                          '--method', 'org.freedesktop.DBus.Properties.Get', interface, name).strip()

    def player(self, name):
        return self.get('org.mpris.MediaPlayer2.Player', name)

    def call(self, method):
        return self.gdbus('call', '--session', '--dest', self.name, '--object-path', M.OBJECT_PATH,
                          '--method', f'org.mpris.MediaPlayer2.Player.{method}')

    def until(self, check, what, timeout=15):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if check():
                return
            time.sleep(0.2)
        self.fail(f'timed out waiting for {what}')

    def keys(self):
        path = self.dir / 'keys'
        return path.read_text().split() if path.exists() else []

    def test_state_commands_and_signals(self):
        monitor = subprocess.Popen(['gdbus', 'monitor', '--session', '--dest', 'org.freedesktop.DBus'],
                                   env=self.env, stdout=subprocess.PIPE, text=True)
        try:
            self.start('--identity', 'Android TV (Lepton)')
            self.assertEqual(self.get('org.mpris.MediaPlayer2', 'Identity'), "(<'Android TV (Lepton)'>,)")
            self.until(lambda: 'Playing' in self.player('PlaybackStatus'), 'Playing')
            self.assertIn("'xesam:title': <'Big Buck Bunny, Blender'>", self.player('Metadata'))
            self.assertEqual(self.player('CanGoNext'), '(<true>,)')
            self.assertEqual(self.player('CanSeek'), '(<false>,)')
            self.call('PlayPause')
            self.until(lambda: 'Paused' in self.player('PlaybackStatus'), 'Paused after PlayPause')
            self.call('PlayPause')
            self.until(lambda: 'Playing' in self.player('PlaybackStatus'), 'Playing after PlayPause')
            for method in ('Next', 'Previous', 'Stop', 'Play', 'Pause'):
                self.call(method)
            self.until(lambda: len(self.keys()) == 7, 'seven key events')
            self.assertEqual(self.keys(), ['KEYCODE_MEDIA_PAUSE', 'KEYCODE_MEDIA_PLAY', 'KEYCODE_MEDIA_NEXT',
                                           'KEYCODE_MEDIA_PREVIOUS', 'KEYCODE_MEDIA_STOP', 'KEYCODE_MEDIA_PLAY',
                                           'KEYCODE_MEDIA_PAUSE'])
            # Nothing playing in Android: Stopped, so desktop players keep the keys.
            (self.dir / 'dumpsys').write_text(dump(active='false'))
            self.until(lambda: 'Stopped' in self.player('PlaybackStatus'), 'Stopped')
            self.assertEqual(self.player('CanPlay'), '(<false>,)')
            # Seek and SetPosition are not offered and send nothing.
            self.call('Seek')
            time.sleep(1)
            self.assertEqual(len(self.keys()), 7)
        finally:
            monitor.terminate()
            monitor.wait()
            monitor.stdout.close()
        self.helper.terminate()
        self.assertEqual(self.helper.wait(timeout=10), 0)
        self.until(lambda: self.name not in self.names(), 'the name to be released')

    def test_it_stops_by_itself_when_the_instance_is_gone(self):
        self.start()
        (self.dir / 'gone').touch()
        self.assertEqual(self.helper.wait(timeout=30), 0)
        self.assertIn('the instance has stopped', self.helper.stdout.read())
        self.until(lambda: self.name not in self.names(), 'the name to be released')

    def test_without_a_session_bus_it_explains_and_exits(self):
        env = {k: v for k, v in os.environ.items() if k != 'DBUS_SESSION_BUS_ADDRESS'}
        env['XDG_RUNTIME_DIR'] = str(self.dir)
        result = subprocess.run([sys.executable, '-I', str(TOOL), 'lepton-test'], env=env, capture_output=True,
                                text=True, timeout=30)
        self.assertEqual(result.returncode, 0)
        self.assertIn('no session bus; media controls are off', result.stdout)


class LauncherTests(unittest.TestCase):
    def test_the_launcher_starts_it_without_steam_preloads_and_stops_it_in_teardown(self):
        text = (ROOT / 'compat_tool/lepton').read_text()
        self.assertIn('exec env -u LD_PRELOAD -u LD_LIBRARY_PATH python3 -I "${helper}"', text)
        teardown = text[text.index('function teardown()'):]
        self.assertLess(teardown.index('stop_lepton_media_controls'), teardown.index('kill_container'))
        self.assertEqual(re.findall(r'"lepton-media-controls": "(\d+)"',
                                    (ROOT / 'image-14/scripts/lib/host-tools.json').read_text()), ['0755'])


if __name__ == '__main__':
    unittest.main()
