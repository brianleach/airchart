"""Query the exported archive: python query.py --artist "Metallica" [--song ...] [--date 1989-06] [--rank 1]"""

import argparse
import sqlite3
from pathlib import Path

DB = Path(__file__).parent / "data" / "dial-mtv" / "out" / "dial_mtv.sqlite"


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--artist")
    p.add_argument("--song")
    p.add_argument("--date", help="prefix match: 1989, 1989-06, 1989-06-12")
    p.add_argument("--rank", type=int)
    p.add_argument("--region", choices=["US", "EU"])
    p.add_argument("--db", type=Path, default=DB)
    args = p.parse_args()

    where, params = [], []
    if args.artist:
        where.append("(e.artist_normalized LIKE ? OR e.artist_raw LIKE ?)")
        params += [f"%{args.artist}%"] * 2
    if args.song:
        where.append("(e.song_normalized LIKE ? OR e.song_raw LIKE ?)")
        params += [f"%{args.song}%"] * 2
    if args.date:
        where.append("b.air_date LIKE ?")
        params.append(f"{args.date}%")
    if args.rank:
        where.append("e.rank = ?")
        params.append(args.rank)
    if args.region:
        where.append("b.region = ?")
        params.append(args.region)
    sql = ("SELECT b.air_date, b.region, e.rank, e.artist_normalized, e.song_normalized, e.confidence, e.source_url "
           "FROM entries e JOIN broadcasts b USING (broadcast_id)"
           + (" WHERE " + " AND ".join(where) if where else "")
           + " ORDER BY b.air_date, e.rank")
    rows = sqlite3.connect(args.db).execute(sql, params).fetchall()
    for date, region, rank, artist, song, conf, url in rows:
        print(f"{date or 'undated':10}  {region}  #{rank:<2}  {artist} - {song}  ({conf:.2f})  {url}")
    print(f"{len(rows)} entries")


if __name__ == "__main__":
    main()
