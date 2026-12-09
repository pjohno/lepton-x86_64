# SPDX-License-Identifier: MIT
"""Read-only, bounded shell completion from the actual argparse definitions."""
import argparse
import contextlib
import io
import os
from pathlib import Path
import signal
import shlex
import sys
import android_library as lib


def packages(command):
    found=lib.configured()
    if not found:return []
    root,settings=found;lib.check_available(root,settings)
    values=[]
    for directory in lib.app_entries(root):
        try:_,_,apk=lib.load_app(root,directory.name)
        except (OSError,ValueError):continue
        values.append((directory.name,apk))
    applicable=list(values)
    try:
        # Cheap positive filtering only; ambiguous ownership never hides games.
        if command in ('add-to-menu','remove-from-menu'):
            import lepton_menu
            filtered=[]
            for package,apk in values:
                record=lepton_menu.lookup(settings['id'],package)
                present=bool(record and lepton_menu.owned(record))
                if present==(command=='remove-from-menu'):filtered.append((package,apk))
            values=filtered
        if command in ('add-to-steam','remove-from-steam'):
            import lepton_steam
            steam=lepton_steam.steam_root(required=False)
            if steam:
                shortcuts,complete=lepton_steam.all_shortcuts(steam)
                if complete and not (command=='add-to-steam' and len(lepton_steam.steam_users(steam))>1):
                    targets={os.path.realpath(s['exe'].strip('"')) for s in shortcuts}
                    values=[(p,a) for p,a in values if (str(a.resolve()) in targets)==(command=='remove-from-steam')]
            elif command=='remove-from-steam':return []
    except (OSError,ValueError,KeyError):values=applicable
    return [p for p,_ in values]


def profile_ids(package=None):
    # Metadata-only discovery, including custom --data-root receipts and older
    # connected libraries. Never instantiate Environment or query containers.
    import android_profiles as profiles
    import lepton_steam
    paths=[];seen=set()
    def add(path,location,apps=None):
        if str(path) in seen or not profiles.is_real_dir(path):return
        found=profiles.identify(path)
        if not found or (package and (found.get('managed') or {}).get('package')!=package):return
        seen.add(str(path))
        paths.append(dict(path=str(path),location=location,steam_library=str(apps.parent) if apps else None,
                          steam_appid=int(path.name) if apps else None))
    steam=lepton_steam.steam_root(required=False)
    if steam:
        for apps,available in lepton_steam.library_folders(steam):
            parent=apps/'compatdata'
            if available and profiles.is_real_dir(parent):
                for path in parent.iterdir():
                    if path.name.isdigit():add(path,'steam',apps)
    libraries=lib.known_libraries()
    configured=lib.configured()
    if configured:libraries[configured[1]['id']]=str(configured[0])
    roots=[profiles.standalone_root()];connected=[]
    for identity,location in libraries.items():
        root=Path(location)
        if lib.marker_id(root)==identity:
            roots.append(root/lib.PROFILES);connected.append(root)
    for parent in roots:
        if profiles.is_real_dir(parent):
            for path in parent.iterdir():add(path,'standalone')
    for root in connected:
        for directory in lib.app_entries(root):
            for receipt in lib.profile_receipts(directory):
                path=receipt.get('profile')
                if isinstance(path,str) and Path(path).is_absolute():add(Path(path),'other')
    profiles.assign_ids(paths)
    return [p['id'] for p in paths]


def files(prefix,extensions=None):
    path=Path(os.path.expanduser(prefix or '.'))
    parent=path if prefix.endswith('/') else path.parent
    base='' if prefix.endswith('/') else (Path(prefix).name if prefix else '')
    shown=prefix[:len(prefix)-len(base)] if base else prefix
    result=[]
    for item in parent.iterdir():
        if not item.name.startswith(base):continue
        if item.is_dir():result.append(shown+item.name+'/')
        elif extensions is None or item.suffix.lower() in extensions:result.append(shown+item.name)
    return result


def candidates(make_parser,words):
    words=list(words) or [''];prefix=words[-1];tokens=words[:-1]
    parser=make_parser();positionals=[];index=0;waiting=None
    # Traverse argparse actions without parse_args (no error output or dispatch).
    while index<len(tokens):
        token=tokens[index];index+=1
        if waiting:
            waiting=None;continue
        option,value=(token.split('=',1)+[None])[:2] if '=' in token else (token,None)
        action=parser._option_string_actions.get(option)
        if action:
            if action.nargs!=0 and value is None:waiting=action
            continue
        sub=next((a for a in parser._actions if isinstance(a,argparse._SubParsersAction) and token in a.choices),None)
        if sub:
            parser=sub.choices[token];positionals=[];continue
        positionals.append(token)
    equals=''
    if waiting is None and prefix.startswith('-') and '=' in prefix:
        flag,prefix=prefix.split('=',1)
        waiting=parser._option_string_actions.get(flag);equals=flag+'='
    if prefix.startswith('-') and waiting is None:
        return [o for o in parser._option_string_actions if o.startswith(prefix)]
    dest=waiting.dest if waiting else None
    if not waiting:
        sub=next((a for a in parser._actions if isinstance(a,argparse._SubParsersAction)),None)
        positional=[a for a in parser._actions if not a.option_strings and not isinstance(a,argparse._SubParsersAction)]
        # A positional package may precede config's nested command.
        needed=sum(1 for a in positional if a.nargs not in ('*','?'))
        if sub and len(positionals)>=needed:return [name for name in sub.choices if name.startswith(prefix)]
        if positional:
            action=positional[min(len(positionals),len(positional)-1)]
            if len(positionals)<len(positional) or action.nargs in ('+','*'):dest=action.dest
    command=tokens[0] if tokens else ''
    if dest=='package':values=packages(command)
    elif dest=='tool_ids' and command=='tools':
        import lepton_steam
        values=[t['dir'] if t['conflict'] or t['kind']!='install' else t['id']
                for t in lepton_steam.manage_module().discover(read_only=True)]
    elif dest in ('tool_id','tool'):
        import lepton_steam
        values=[t['id'] for t in lepton_steam.manage_module().valid_installs(read_only=True)]
        if command=='tools' and 'standalone-default' in tokens:values.append('clear')
    elif dest=='profile':values=profile_ids(next((t for t in tokens[1:] if lib.PACKAGE.fullmatch(t)),None) if command=='reset' else None)
    elif dest=='id' and command=='containers':
        import lepton_stale_resources
        values=[r['id'] for r in lepton_stale_resources.inventory()]
    elif dest=='id' and command=='retained':
        import lepton_retention
        values=[r['id'] for r in lepton_retention.read_all()]
    elif dest in ('file','obb','path','data_root','steam_library','userdata','library_path'):
        values=files(prefix,lib.IMPORT_FORMATS if dest=='file' and command in ('install','update','inspect') else ('.obb',) if dest=='obb' else None)
    elif dest=='appid':
        import lepton_steam
        steam=lepton_steam.steam_root(required=False)
        values=[str(s['appid']) for s in lepton_steam.all_shortcuts(steam)[0]] if steam else []
    else:values=[]
    return sorted({equals+v for v in values if isinstance(v,str) and v.startswith(prefix) and all(ord(c)>=32 and ord(c)!=127 for c in v)})


def main(make_parser,words):
    # A hung/disconnected filesystem must not hang an interactive shell. The
    # entire backend runs in its own process; the deadline leaves no locks/data.
    def expired(*_):raise TimeoutError('completion deadline')
    old=signal.signal(signal.SIGALRM,expired);signal.setitimer(signal.ITIMER_REAL,.75)
    try:
        if words and words[0]=='--shell=bash':
            cleaned=[]
            for word in words[1:]:
                try:
                    parsed=shlex.split(word,comments=False,posix=True)
                    cleaned.append(parsed[0] if len(parsed)==1 else word)
                except ValueError:cleaned.append(word[1:] if word[:1] in (chr(34),chr(39)) else word)
            words=cleaned
        with contextlib.redirect_stderr(io.StringIO()):result=candidates(make_parser,words)
        sys.stdout.write('\n'.join(result)+('\n' if result else ''))
    except (Exception,SystemExit):pass
    finally:signal.setitimer(signal.ITIMER_REAL,0);signal.signal(signal.SIGALRM,old)
    return 0


def install():
    """Install only owned user definitions. No shell startup file modifications."""
    data=Path(os.environ.get('XDG_DATA_HOME') or Path.home()/'.local/share').expanduser().resolve()
    config=Path(os.environ.get('XDG_CONFIG_HOME') or Path.home()/'.config').expanduser().resolve()
    source=Path(__file__).resolve().parent/'completions'
    for name,target in (('leptron.bash',data/'bash-completion/completions/leptron'),
                        ('_leptron',data/'zsh/site-functions/_leptron'),
                        ('leptron.fish',config/'fish/completions/leptron.fish')):
        path=source/name
        if not path.is_file():continue
        blob=path.read_bytes()
        if b'LEPTRON_COMPLETION=1' not in blob:raise ValueError('Unidentified completion definition')
        target.parent.mkdir(parents=True,exist_ok=True)
        if target.parent.resolve()!=target.parent or target.is_symlink():raise ValueError('Unsafe shell completion destination')
        if target.exists() and b'LEPTRON_COMPLETION=1' not in target.read_bytes():continue # user-owned
        import tempfile
        with tempfile.NamedTemporaryFile(dir=target.parent,delete=False) as stream:
            temporary=Path(stream.name)
            try:
                stream.write(blob);stream.flush();os.fsync(stream.fileno());temporary.chmod(0o644);temporary.replace(target)
            finally:temporary.unlink(missing_ok=True)
