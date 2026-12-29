"""Build a relocatable Windows installer using the Windows embeddable CPython runtime."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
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


VISION_BUILD_ONLY = frozenset(('onnxruntime','flatbuffers','protobuf','packaging'))


def vision_dependencies(lock):
    runtime, build_only = [], []
    for line in lock.read_text(encoding='utf8').splitlines():
        spec = line.partition('#')[0].strip()
        if not spec:
            continue
        package, sep, version = spec.partition('==')
        if not sep or not version or not package.replace('-','').replace('_','').isalnum():
            raise ValueError('expected a pinned OCR dependency')
        (build_only if package.lower() in VISION_BUILD_ONLY else runtime).append(spec)
    if {s.split('==')[0].lower() for s in build_only} != VISION_BUILD_ONLY:
        raise ValueError('incomplete OCR build dependencies')
    return runtime, build_only


def install_pins(destination, specs):
    subprocess.run([sys.executable,'-m','pip','install','--quiet','--disable-pip-version-check',
                    '--no-compile','--only-binary=:all:','--no-deps','--target',destination,*specs],
                   check=True)


def omit_build_launchers(packages):
    # pip --target generates CLI wrappers with an absolute build-host
    # interpreter path. We import the libraries via the bundled Python.
    # Remove only those entry points and their wheel inventory rows.
    directory = packages / 'bin'
    launchers = ('f2py.exe', 'numpy-config.exe', 'numba', 'rapidocr_onnxruntime.exe')
    files = [directory / name for name in launchers if (directory / name).is_file()]
    if not files:
        return
    if directory.resolve() != packages.resolve() / 'bin':
        raise ValueError('Unexpected entry point directory')
    names = {('../../bin/' + path.name).encode('ascii') for path in files}
    for record in packages.glob('*.dist-info/RECORD'):
        data = record.read_bytes()
        kept = b''.join(row for row in data.splitlines(keepends=True)
                        if row.partition(b',')[0] not in names)
        if kept != data:
            record.write_bytes(kept)
    for path in files:
        path.unlink()


def configure_vision(root, env, metadata_tools):
    """Only the build machine imports ORT, to read the original character metadata."""
    scripts = root/'.venv/Scripts'
    package = scripts/'packages/rapidocr_onnxruntime'
    source = package/'utils.py'
    verify(source,'79771fff1c3155b907f2b15c62d02af7b4e0ed0d9681a4ec816a46ade06ab873')
    model = package/'models/ch_PP-OCRv3_rec_infer.onnx'
    subprocess.run([scripts/'python.exe','-B','-c',
        'import sys; sys.path.insert(0,sys.argv[2]); import onnxruntime as ort; '
        'from pathlib import Path; p=Path(sys.argv[1]); '
        'chars=ort.InferenceSession(str(p)).get_modelmeta().custom_metadata_map["character"]; '
        'assert len(chars.splitlines())>6000; p.with_suffix(".characters").write_bytes(chars.encode("utf8"))',
        model,metadata_tools],cwd=root,env=env,check=True)
    text=source.read_text(encoding='utf8')
    text=text[:text.index('from onnxruntime import')] + text[text.index('from PIL import'):]
    text=(text[:text.index('class OrtInferSession(')] +
          '# Modified for WoWS Autopilot: use the OpenCV CPU backend.\n'
          'from wows_autopilot.opencv_ocr import OpenCVSession as OrtInferSession\n\n' +
          text[text.index('class ONNXRuntimeError('):])
    source.write_text(text,encoding='utf8',newline='\n')
    subprocess.run([scripts/'python.exe','-B','-c',
        'import importlib.util, numpy as np; assert importlib.util.find_spec("onnxruntime") is None; '
        'from rapidocr_onnxruntime import RapidOCR; ocr=RapidOCR(use_angle_cls=False); '
        'ocr(np.zeros((360,640,3),dtype=np.uint8)); '
        'ocr.text_recognizer([np.zeros((48,320,3),dtype=np.uint8)])'],
        cwd=root,env=env,check=True)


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
    (root/'version.txt').write_text('1.0.34',encoding='ascii')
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
        lock=root/f'requirements-{name}.txt'
        if name=='vision-lock':
            runtime, build_only = vision_dependencies(lock)
            install_pins(scripts/'packages',runtime)
        else:
            install_pins(scripts/'packages',['-r',lock])
        omit_build_launchers(scripts/'packages')
    env = dict(os.environ, PATH=os.environ['SystemRoot']+r'\System32')
    with tempfile.TemporaryDirectory(prefix='ocr-metadata-',dir=cache) as temporary:
        install_pins(Path(temporary),build_only)
        configure_vision(root,env,temporary)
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
    # Publishing, not ZIP creation, owns the acceptance and retirement step.
    from installer.release_cleanup import record_build
    record_build(package_path)
    print(package_path, package_path.stat().st_size)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('destination', type=Path)
    target = parser.parse_args().destination.resolve()
    build(target)
    package(target)
