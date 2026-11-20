"""Read locally bundled viewer assets without loading the solver/export stack."""

from pathlib import Path

_VIEWER_ASSET_DIR = (
    Path(__file__).resolve().parents[1] / "presentation" / "static" / "loading_viewer"
)


def loading_viewer_assets(asset_dir: Path = _VIEWER_ASSET_DIR) -> dict[str, str]:
    """Load the checked-in offline viewer bundles or fail visibly."""
    names = ("component.js", "standalone.js", "viewer.css", "THREE_LICENSE.txt")
    missing = [name for name in names if not (asset_dir / name).is_file()]
    if missing:
        raise RuntimeError(f"loading_viewer_assets_missing:{','.join(missing)}")
    return {name: (asset_dir / name).read_text(encoding="utf-8") for name in names}
