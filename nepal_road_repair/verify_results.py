"""Run on a local result folder. Requires Python 3 standard library only."""

import hashlib, json, sqlite3
from pathlib import Path
from contextlib import closing


def features(path):
    """Hash feature values including WKB, not SQLite header or WAL bookkeeping."""
    data = {}
    with closing(
        sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)
    ) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        for (tbl,) in db.execute(
            "SELECT table_name FROM gpkg_contents WHERE data_type='features' ORDER BY table_name"
        ):
            name = '"' + tbl.replace('"', '""') + '"'
            cur = db.execute("SELECT * FROM " + name + " ORDER BY fid")
            h = hashlib.sha256()
            h.update(json.dumps([d[0] for d in cur.description]).encode())
            for row in cur:
                h.update(
                    json.dumps(
                        row, default=lambda v: {"blob": v.hex()}, separators=(",", ":")
                    ).encode()
                    + b"\n"
                )
            data[tbl] = h.hexdigest()
    if not data:
        raise ValueError("No feature layers to check.")
    return data


def verify(folder):
    folder = Path(folder)
    result = features(folder / "road_repair.gpkg")
    if result != json.loads((folder / "feature_hashes.json").read_text()):
        raise ValueError("GeoPackage features have changed.")
    for row in (folder / "SHA256.txt").read_text().splitlines():
        digest, name = row.split("  ", 1)
        if (
            name != Path(name).name
            or hashlib.sha256((folder / name).read_bytes()).hexdigest() != digest
        ):
            raise ValueError("Output file has changed: " + name)
    return len(result)


if __name__ == "__main__":
    import sys

    print(
        "Verified files and",
        verify(sys.argv[1] if len(sys.argv) > 1 else Path(__file__).parent),
        "feature layers.",
    )
