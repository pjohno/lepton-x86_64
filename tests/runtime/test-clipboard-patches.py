#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Host clipboard framework patches: apply as a stack, keep the scope minimal."""
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
PATCHES = ROOT / 'image-14/android_vendor_valve/patches/base-patches-34'
UPSTREAM = PATCHES / 'frameworks/base/0029-clipboard-Talk-with-waydroid-host-service-to-get-cli.patch'
LEPTON = PATCHES / 'frameworks/base/0030-lepton-clipboard-tolerate-a-missing-host-clipboard-HAL.patch'
PRIVACY = PATCHES / 'frameworks/base/0031-lepton-clipboard-keep-sensitive-clips-in-Android-sharing-opt-out.patch'
HWC_OPT_OUT = ROOT / 'image-14/patches/0031-hwc-clipboard-sharing-opt-out.patch'
SERVICE = 'services/core/java/com/android/server/clipboard/ClipboardService.java'


def old_sides(patch):
    """Rebuild each file's reviewed old-side context from the patch hunks."""
    files, current, position = {}, None, None
    for line in patch.read_text().splitlines(keepends=True):
        if line.startswith('--- a/'):
            current = files.setdefault(line[6:].strip(), ['\n'] * 1200)
            position = None
        elif line.startswith('+++ '):
            continue
        elif (match := re.match(r'@@ -(\d+)', line)):
            position = int(match[1]) - 1
        elif current is not None and position is not None and line[:1] in (' ', '-'):
            current[position] = line[1:]
            position += 1
    return files


class ClipboardPatchTests(unittest.TestCase):
    def test_upstream_and_lepton_patches_apply_in_order(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name, lines in old_sides(UPSTREAM).items():
                (root / name).parent.mkdir(parents=True, exist_ok=True)
                (root / name).write_text(''.join(lines))
            for patch in (UPSTREAM, LEPTON, PRIVACY):
                # Fill in context the earlier patches did not show, never replace any.
                for name, lines in old_sides(patch).items():
                    current = (root / name).read_text().splitlines(keepends=True)
                    current += ['\n'] * (len(lines) - len(current))
                    for index, line in enumerate(lines):
                        if current[index] == '\n':
                            current[index] = line
                    (root / name).write_text(''.join(current))
                subprocess.run(['git', 'apply', '--check', str(patch)], cwd=root, check=True)
                subprocess.run(['git', 'apply', str(patch)], cwd=root, check=True)
            service = (root / SERVICE).read_text()
            # A missing HAL must never abort system_server.
            self.assertIn('catch (RemoteException | NoSuchElementException e)', service)
            self.assertNotIn('mWaydroidClipboard.getClipboardData', service)
            self.assertNotIn('mWaydroidClipboard.sendClipboardData', service)
            # Host text is offered where Android returns its own clip, after its read
            # checks (focus, AppOps, locked device) and access notification.
            own = service.index('scheduleAutoClear(userId, intendingUid, intendingDeviceId);')
            self.assertLess(own, service.index('host.getClipboardData()'))
            self.assertLess(service.index('host.getClipboardData()', own), service.index('return clipboard.primaryClip;', own))
            self.assertIn('"vendor.waydroid.clipboard-V1.0-java"', (root / 'services/core/Android.bp').read_text())
            # Sensitive clips stay in Android; the check guards the only host send.
            self.assertEqual(service.count('host.sendClipboardData('), 1)
            send = service.index('host.sendClipboardData(')
            self.assertIn('!isSensitiveClip(clip)', service[send - 200:send])
            self.assertIn('extras.getBoolean(ClipDescription.EXTRA_IS_SENSITIVE, false)', service)
            # Stale host text never replaces a clip Android kept to itself.
            self.assertIn('!waydroidPaste.equals(mHostTextWhenLocalClipKept)', service)
            # The opt-out disables every host lookup.
            lookup = service.index('private IWaydroidClipboard waydroidClipboard() {')
            self.assertLess(service.index('if (!mHostClipboardSharing)', lookup),
                            service.index('IWaydroidClipboard.getService(false)', lookup))
            self.assertIn('SystemProperties.getBoolean("ro.lepton.clipboard_sharing", true)', service)

    def test_hwc_opt_out_skips_the_host_selection_listener(self):
        patch = HWC_OPT_OUT.read_text()
        added = ''.join(line[1:] + '\n' for line in patch.splitlines() if line.startswith('+') and not line.startswith('+++'))
        guard = added.index('if (property_get_bool("ro.lepton.clipboard_sharing", true)) {')
        self.assertLess(guard, added.index('new WaydroidClipboard(pdev->display)'))
        self.assertLess(guard, added.index('registerAsService()'))
        for script in ('image-14/scripts/prepare-x86_64.sh', 'image-14/scripts/lib/image-provenance.sh'):
            self.assertIn('0031-hwc-clipboard-sharing-opt-out.patch', (ROOT / script).read_text())

    def test_scope_excludes_toolbar_and_autofill_changes(self):
        for patch in (UPSTREAM, LEPTON, PRIVACY):
            self.assertNotIn('TextView.java', patch.read_text())
        # Upstream's reworked 0013 also starts AutoFill; ours keeps it disabled.
        disable = (PATCHES / 'frameworks/base/0013-lepton-disable-many-more-services.patch').read_text()
        # One comment spans MMS to TranslationService, AutoFill included.
        mms = disable.index('t.traceBegin("StartMmsService")')
        self.assertGreater(disable.index('+        */', mms), disable.index('TranslationService not defined by OEM', mms))
        self.assertNotIn('From: Lepton', UPSTREAM.read_text().split('\n', 2)[1])

    def test_boot_jar_allowlist_covers_the_clipboard_interface(self):
        allow = (PATCHES / 'build/soong/0003-Add-vendor.waydroid.window-to-the-package-allowlist.patch').read_text()
        patterns = [line[1:] for line in allow.splitlines() if line.startswith('+vendor.')]
        self.assertTrue(any(re.fullmatch(p, 'vendor.waydroid.clipboard.V1_0') for p in patterns), patterns)
        self.assertTrue(any(re.fullmatch(p, 'vendor.waydroid.window.V1_0') for p in patterns), patterns)


if __name__ == '__main__':
    unittest.main()
