"""Build a relocatable Windows installer using the Windows embeddable CPython runtime."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import urllib.request
import zipfile

import deploy
import solver

PYTHON = '3.13.12'
PY_SHA = '76f238f606250c87c6beac75dccd35ee99070a13490555936abb6cb64ecce3d0'
NODE = '24.14.1'
NODE_SHA = '58e74bf02fc5bbacc41dcb8bef089961cd5bddd37830b87784e4fc624d145d1f'


def verify(path, expected):
    with path.open('rb') as stream:
        if hashlib.file_digest(stream, 'sha256').hexdigest() != expected:
            raise ValueError(f'Unexpected file hash for {path}')


def download(url, path):
    if not path.exists():
        part = path.with_suffix('.download')
        urllib.request.urlretrieve(url, part)
        part.replace(path)
    return path


def build(destination):
    if sys.version_info[:2] != (3, 13) or sys.platform != 'win32':
        raise RuntimeError('Build with Windows CPython 3.13 x64')
    cache = deploy.ROOT / 'output'
    cache.mkdir(exist_ok=True)
    filename = f'python-{PYTHON}-embed-amd64.zip'
    python = download(f'https://www.python.org/ftp/python/{PYTHON}/{filename}', cache/filename)
    verify(python, PY_SHA)
    node = Path(shutil.which('node.exe'))
    verify(node, NODE_SHA)
    license_file = download(f'https://raw.githubusercontent.com/nodejs/node/v{NODE}/LICENSE',
                            cache/'node-license.txt')
    destination.mkdir(parents=True, exist_ok=False)
    root = destination/'WoWSAutopilot'
    deploy.stage(root)
    (root/'version.txt').write_text('1.0.5',encoding='ascii')
    subprocess.run(['powershell.exe','-NoProfile','-ExecutionPolicy','Bypass','-File',
                    deploy.ROOT/'installer/Build.ps1','-UpdaterOnly','-Output',root/'updater.bin'],check=True)
    (root/'Update.cmd').write_text(
        '@echo off\ncd /d "%~dp0" || exit /b 1\n'
        '".venv-runtime\\Scripts\\python.exe" -B portable_service.py update\n'
        'if errorlevel 1 (pause & exit /b 1)\n',encoding='ascii')
    shutil.copyfile(deploy.ROOT/'portable_service.py',root/'portable_service.py')
    (destination/'Install.cmd').write_text(
        '@echo off\ncd /d "%~dp0WoWSAutopilot" || exit /b 1\n'
        '".venv-runtime\\Scripts\\python.exe" -B portable_service.py install %*\n'
        'if errorlevel 1 (pause & exit /b 1)\necho Installation complete.\n', encoding='ascii')
    (root/'Disable.cmd').write_text(
        '@echo off\ncd /d "%~dp0" || exit /b 1\n'
        '".venv-runtime\\Scripts\\python.exe" -B portable_service.py disable\npause\n', encoding='ascii')
    shutil.copyfile(node, root/'node.exe')
    shutil.copyfile(license_file, root/'NODE-LICENSE.txt')
    manifest = root/'vm-runtime-manifest.json'
    data = json.loads(manifest.read_bytes())
    data['files']['node.exe'] = NODE_SHA
    for name in ('Update.cmd','updater.bin'):
        data['files'][name] = hashlib.sha256((root/name).read_bytes()).hexdigest()
    data['files']['version.txt'] = hashlib.sha256((root/'version.txt').read_bytes()).hexdigest()
    data['files']['portable_service.py'] = hashlib.sha256((root/'portable_service.py').read_bytes()).hexdigest()
    manifest.write_text(json.dumps(data, indent=2), encoding='utf8')
    for folder, name in [('.venv-runtime','runtime-vm'), ('.venv','vision-lock')]:
        scripts = root/folder/'Scripts'
        with zipfile.ZipFile(python) as archive:
            archive.extractall(scripts)
        (scripts/'python313._pth').write_text(
            'python313.zip\n.\npackages\n..\\..\n..\\..\\tools\nimport site\n',encoding='ascii')
        subprocess.run([sys.executable,'-m','pip','install','--quiet','--disable-pip-version-check',
                        '--no-compile','--only-binary=:all:','--no-deps','-r',root/f'requirements-{name}.txt',
                        '--target',scripts/'packages'], check=True)
    env = dict(os.environ, PATH=os.environ['SystemRoot']+r'\System32')
    subprocess.run([root/'.venv/Scripts/python.exe','-B','-c',
                    'from rapidocr_onnxruntime import RapidOCR; RapidOCR(use_angle_cls=False)'],
                   cwd=root, env=env, check=True)
    subprocess.run([root/'.venv-runtime/Scripts/python.exe','-B','-c','import solver, portable_service'],
                   cwd=root, env=env, check=True)
    subprocess.run([root/'.venv-runtime/Scripts/python.exe','-B','solver.py','verify'],
                   cwd=root, env=env, check=True)


def package(destination):
    package_path = destination.with_suffix('.zip')
    with zipfile.ZipFile(package_path, 'x', zipfile.ZIP_DEFLATED, compresslevel=2) as archive:
        for file in destination.rglob('*'):
            if file.is_file() and '__pycache__' not in file.parts:
                archive.write(file, file.relative_to(destination))
    print(package_path, package_path.stat().st_size)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('destination', type=Path)
    target = parser.parse_args().destination.resolve()
    build(target)
    package(target)
