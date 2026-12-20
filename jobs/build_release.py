"""Create a release archive without repository metadata or local state."""
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parents[1]
PUBLIC = {
    "": ".env.example .gitignore README.md GITHUB_UPLOAD.md LICENSE app.py requirements.txt",
    ".github/workflows": "tests.yml",
    "jobs": "__init__.py daily_scan.py build_release.py",
    "providers": "__init__.py ai.py chart_data.py indicator_worker.py credential_vault.py indicator_client.py public_data.py feeds.py opening.py quant.py screen_data.py seat_labels.py",
    "licensed": "indicator-key.json win-amd64-cp311.bin",
    "static": "app.css app.js stock-terminal.js images/dragon-background.webp",
    "templates": "index.html",
    "strategies": "__init__.py README.md engine.py formula.py scanner.py 龙头启动.txt 龙头主升.txt 龙头二波.txt 龙加速.txt 龙头基因.txt 趋势龙头.txt",
    "tests": "test_leader.py test_ai.py test_market.py test_quant.py test_account.py test_license.py stock-terminal.test.js daily.test.js",
}


def build():
    target = ROOT / "dist" / "market-panel.zip"
    target.parent.mkdir(exist_ok=True)
    temp = target.with_suffix(".tmp")
    with ZipFile(temp, "w", compression=ZIP_DEFLATED) as archive:
        for folder, names in PUBLIC.items():
            for filename in names.split():
                path = ROOT / folder / filename
                if path.resolve() != path:
                    raise ValueError(f"Refusing linked file {path.name}")
                archive.write(path, path.relative_to(ROOT))
    temp.replace(target)
    return target


if __name__ == "__main__":
    print(build())
