"""Script automatizado para compilar Downfry en ejecutable .exe y paquete .zip portable.
Ejecutar con:
    python build_exe.py
    python build_exe.py --zip
"""

import argparse
import hashlib
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

from downfry import __version__


def create_portable_zip(dist_app_dir: Path, output_dir: Path, tag_name: str | None = None) -> tuple[Path, Path]:
    version_label = tag_name or f"v{__version__}"
    if not version_label.startswith("v"):
        version_label = f"v{version_label}"

    # Incluir documentación y licencia en el paquete portable
    for doc_name in ("README.md", "LICENSE"):
        src_doc = Path(doc_name)
        if src_doc.exists():
            shutil.copy2(src_doc, dist_app_dir / doc_name)

    zip_name = f"Downfry-{version_label}-Windows-Portable.zip"
    zip_path = output_dir / zip_name
    if zip_path.exists():
        zip_path.unlink()

    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for file_path in sorted(dist_app_dir.rglob("*")):
            if file_path.is_file():
                arcname = file_path.relative_to(dist_app_dir)
                zf.write(file_path, arcname)

    sha256_hash = hashlib.sha256()
    with open(zip_path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            sha256_hash.update(chunk)
    digest = sha256_hash.hexdigest()

    sums_path = output_dir / "SHA256SUMS.txt"
    sums_path.write_text(f"{digest}  {zip_name}\n", encoding="utf-8")
    return zip_path, sums_path


def build(make_zip: bool = False, tag_name: str | None = None):
    print("=" * 60)
    print(f"Iniciando compilación de Downfry v{__version__} para Windows...")
    print("=" * 60)

    spec_file = Path("packaging") / "Downfry.spec"
    if not spec_file.exists():
        print(f"Error: No se encontró el archivo spec en {spec_file}")
        sys.exit(1)

    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        str(spec_file),
    ]

    print("Ejecutando PyInstaller...")
    res = subprocess.run(cmd)
    if res.returncode != 0:
        print("\nOcurrió un error durante la compilación.")
        sys.exit(res.returncode)

    dist_app_dir = Path("dist") / "Downfry"
    exe_path = dist_app_dir / "Downfry.exe"
    print("\n" + "=" * 60)
    print("¡COMPILACIÓN EXITOSA!")
    print(f"Ejecutable generado en: {exe_path.resolve()}")

    if make_zip:
        zip_path, sums_path = create_portable_zip(dist_app_dir, Path("dist"), tag_name=tag_name)
        size_mb = zip_path.stat().st_size / (1024 * 1024)
        print(f"Paquete portable generado en: {zip_path.resolve()} ({size_mb:.1f} MB)")
        print(f"Checksums SHA-256 en: {sums_path.resolve()}")

    print("=" * 60)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Compila y empaqueta Downfry para Windows.")
    parser.add_argument("--zip", action="store_true", help="Genera el archivo ZIP portable y SHA256SUMS.txt en dist/.")
    parser.add_argument("--tag", type=str, default=None, help="Etiqueta de versión para el nombre del ZIP (ej. v0.1.0-beta.1).")
    args = parser.parse_args()
    build(make_zip=args.zip, tag_name=args.tag)
