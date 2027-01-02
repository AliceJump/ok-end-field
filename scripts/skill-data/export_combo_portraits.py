"""Package reviewed round portraits for fixed-slot combo recognition.

The source is an already verified local capture, not a runtime dependency.
Raw bundles, extraction scripts and screenshots stay outside this export.
"""

import argparse
import hashlib
import json
import re
import subprocess
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[2]


def reviewed_locations(source, destination):
    common = Path(
        subprocess.check_output(
            ["git", "rev-parse", "--path-format=absolute", "--git-common-dir"], cwd=ROOT, text=True
        ).strip()
    )
    scratch = common.parent.resolve() / "tmp"
    source = Path(source).resolve()
    if not source.is_relative_to(scratch):
        raise ValueError("Portrait capture must stay in the main checkout's ignored tmp directory")
    destination = Path(destination).resolve()
    allowed = (ROOT / "assets/data/combo_portraits", ROOT / "tmp/combo-portrait-reexport")
    if not any(destination == path.resolve() and destination.is_relative_to(ROOT.resolve()) for path in allowed):
        raise ValueError("Output must be the portrait snapshot or its named verification directory")
    return source, destination


def contained_file(directory, relative):
    path = (directory / relative).resolve()
    if not path.is_relative_to(directory):
        raise ValueError("Portrait source/output escapes its reviewed directory")
    return path


# Native portraits carried by the current client bundle that have no
# ultimate-profile row in the packaged skill-timing snapshot yet: the character
# ids come from the product catalog.
NATIVE_KEYS = {
    "chr_0039_mimino": "mimino",
    "chr_0040_sweetpie": "kay",
}
# Native portraits whose catalog row has not shipped: keep the official display
# name and known aliases so the set stays complete without adding them to the
# runtime team candidate catalog.
NAME_ONLY_PORTRAITS = {
    "chr_0037_minghe": ("minghe", "明河", ("夜明河",)),
    "chr_0041_warfarin": ("warfarin", "华法琳", ()),
    "chr_0042_namtch": ("namtch", "南契", ()),
}


def export(source: Path, destination: Path):
    source, destination = reviewed_locations(source, destination)
    # Import only the product's character/profile mapping, never research code.
    import sys

    sys.path.insert(0, str(ROOT))
    from src.data.skill_timing import load_skill_timings

    characters_raw = (ROOT / "assets/data/characters.json").read_bytes()
    characters = json.loads(characters_raw)
    bindings_raw = contained_file(source, "bindings.json").read_bytes()
    bindings = {row["path"]: row for row in json.loads(bindings_raw)}
    owners = {}
    store = load_skill_timings()
    mapped_keys = set(NATIVE_KEYS.values()) | {entry[0] for entry in NAME_ONLY_PORTRAITS.values()}
    for key, row in characters.items():
        if key in mapped_keys:
            continue
        profiles = store.profiles(row["zh"], "ult")
        if not profiles:
            raise ValueError(f"No native character mapping for {key}. Register its native ID in NATIVE_KEYS.")
        for profile in profiles:
            native_id = profile.skill_id.split("_ultimate_skill", 1)[0]
            if re.fullmatch(r"chr_\d{4}_[a-z0-9]+", native_id) is None:
                raise ValueError(f"Unreviewed native id: {native_id}")
            owners[native_id] = (key, row["zh"])
    for native_id, key in NATIVE_KEYS.items():
        if key not in characters:
            raise ValueError(f"Unknown native character key: {key}")
        owners[native_id] = (key, characters[key]["zh"])
    for native_id, (key, name, _extra) in NAME_ONLY_PORTRAITS.items():
        owners[native_id] = (key, characters[key]["zh"] if key in characters else name)
    portrait_directory = contained_file(source, "media/Texture2D")
    paths = sorted(portrait_directory.glob("icon_round_chr_*.png"))
    portraits = {}
    records = []
    for path in paths:
        path = contained_file(portrait_directory, path.name)
        native_id = re.sub(r"_p\d+$", "", path.stem.removeprefix("icon_round_"))
        asset_path = f"Assets/Beyond/DynamicAssets/Gameplay/UI/Sprites/CharRoundIcon/icon_round_{native_id}.png"
        binding = bindings[asset_path]
        with Image.open(path) as image:
            if image.size != (156, 156):
                raise ValueError(f"Unreviewed portrait dimensions: {native_id}")
            tile = image.convert("RGBA").crop((1, 1, 155, 155))
        if native_id in portraits or not re.fullmatch(r"chr_\d{4}_[a-z0-9]+", native_id):
            raise ValueError(f"Invalid combo portrait ID: {native_id}")
        portraits[native_id] = tile
        if native_id not in owners:
            raise ValueError(f"Register {native_id} in NATIVE_KEYS or NAME_ONLY_PORTRAITS before export")
        key, name = owners[native_id]
        extra = NAME_ONLY_PORTRAITS.get(native_id, (None, None, ()))[2]
        aliases = [value for value in (key, name, *extra, native_id) if value]
        records.append(
            {
                "native_id": native_id,
                "character": name,
                "aliases": aliases,
                "asset_path": asset_path,
                "source_png_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                "source_bundle_sha256": binding["sha256"],
                "vfs_path_hash": binding["hash"],
            }
        )
    if missing := owners.keys() - portraits.keys():
        raise ValueError(f"Missing portraits: {sorted(missing)}")
    destination.mkdir(parents=True, exist_ok=True)
    for native_id, portrait in portraits.items():
        portrait.save(contained_file(destination, f"{native_id}.png"))
    manifest = {
        "schema_version": 2,
        "capture": "20261125-current-client-vfs5",
        "character_count": len(characters),
        "characters_sha256": hashlib.sha256(characters_raw).hexdigest(),
        "bindings_sha256": hashlib.sha256(bindings_raw).hexdigest(),
        "portraits": records,
        "scope": "round portrait identity only; not castability, timer, hit or release confirmation",
    }
    contained_file(destination, "index.json").write_bytes(
        (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode()
    )
    print(f"Exported {len(records)} portraits, mapped to {len(characters)} product characters")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--out", type=Path, default=ROOT / "assets/data/combo_portraits")
    args = parser.parse_args()
    export(args.source, args.out)
