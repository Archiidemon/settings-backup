"""Small, dependency-free settings backup CLI. Author: Archiidemon."""
import argparse
import json
import os
from pathlib import Path, PureWindowsPath
import stat
import zipfile


def linked(path):
    if path.is_symlink():
        return True
    return os.name == 'nt' and bool(path.lstat().st_file_attributes & 0x400)


def sources(config):
    data = json.loads(Path(config).read_text(encoding='utf-8'))
    if not isinstance(data, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in data.items()):
        raise ValueError('Config must map application names to path strings')
    result = []
    for label, raw in data.items():
        safe_name(label)
        if '/' in label:
            raise ValueError('Source names must be single path components')
        root = Path(os.path.expandvars(raw)).absolute()
        if not root.exists():
            raise ValueError(f'Source does not exist: {root}')
        if any(linked(p) for p in (root, *root.parents)):
            raise ValueError(f'Linked source is not supported: {root}')
        candidates = [root] if root.is_file() else sorted(root.rglob('*'))
        for path in candidates:
            if linked(path):
                raise ValueError(f'Linked source is not supported: {path}')
            if path.is_file():
                relative = path.name if root.is_file() else path.relative_to(root).as_posix()
                name = f'{label}/{relative}'
                safe_name(name)
                result.append((path, name))
    return result


def safe_name(name):
    parts = name.split('/')
    if not name or PureWindowsPath(name).drive or '\\' in name:
        raise ValueError(f'Unsafe archive path: {name}')
    for part in parts:
        if part in ('', '.', '..') or part.endswith((' ', '.')) or any(c in part for c in ':<>"|?*') or any(ord(c) < 32 for c in part):
            raise ValueError(f'Unsafe archive path: {name}')
        if part.split('.')[0].upper() in {'CON', 'PRN', 'AUX', 'NUL', *(f'COM{i}' for i in range(1, 10)), *(f'LPT{i}' for i in range(1, 10))}:
            raise ValueError(f'Reserved Windows path: {name}')


def save(config, archive):
    files = sources(config)
    output = Path(archive).absolute()
    if any(output == p.absolute() for p, _ in files):
        raise ValueError('Archive cannot be a source file')
    # Exclusive creation also protects an existing backup.
    with output.open('xb') as stream:
        with zipfile.ZipFile(stream, 'w', compression=zipfile.ZIP_DEFLATED) as z:
            for path, name in files:
                z.write(path, name)
    return len(files)


def check_target(target):
    for part in (target, *target.parents):
        if part.exists() or part.is_symlink():
            if linked(part):
                raise ValueError(f'Linked destination is not supported: {part}')
            if part != target and not part.is_dir():
                raise ValueError(f'Parent is not a directory: {part}')


def restore(archive, destination, confirm=None):
    root = Path(destination).absolute()
    count = 0
    with zipfile.ZipFile(archive) as z:
        plan = []
        seen = set()
        for info in z.infolist():
            safe_name(info.filename)
            key = info.filename.casefold()
            if key in seen or info.is_dir() or stat.S_ISLNK(info.external_attr >> 16):
                raise ValueError('Duplicate, directory or linked archive entry')
            seen.add(key)
            target = root.joinpath(*info.filename.split('/'))
            check_target(target)
            plan.append((info, target))
        for info, target in plan:
            check_target(target)
            target.parent.mkdir(parents=True, exist_ok=True)
            content = z.read(info)  # Check CRC before creating/truncating a file.
            try:
                stream = target.open('xb')
            except FileExistsError:
                if not target.is_file() or confirm is None or not confirm(target):
                    continue
                check_target(target)
                stream = target.open('wb')
            with stream:
                stream.write(content)
            count += 1
    return count


def main():
    parser = argparse.ArgumentParser(description='Back up selected application settings to ZIP')
    commands = parser.add_subparsers(dest='command', required=True)
    for action in ('preview', 'save'):
        cmd = commands.add_parser(action)
        cmd.add_argument('config')
        if action == 'save':
            cmd.add_argument('archive')
    cmd = commands.add_parser('restore')
    cmd.add_argument('archive')
    cmd.add_argument('destination')
    args = parser.parse_args()
    try:
        if args.command == 'preview':
            for path, name in sources(args.config):
                print(f'{path} -> {name}')
        elif args.command == 'save':
            print(f'Saved {save(args.config, args.archive)} files')
        else:
            def confirm(path):
                try:
                    return input(f'Overwrite {path}? Type YES to confirm: ') == 'YES'
                except EOFError:
                    return False
            print(f'Restored {restore(args.archive, args.destination, confirm)} files')
    except (OSError, ValueError, zipfile.BadZipFile, RuntimeError) as error:
        parser.exit(1, f'Error: {error}\n')


if __name__ == '__main__':
    main()
