"""Backfill normalized Firestore user prefix-search fields one bounded page at a time.

Run with PYTHONPATH=backend python3 backend/scripts/backfill_user_search_fields.py
and repeat with the printed --cursor until no next cursor is returned.
"""

import argparse

from app.api.auth import _firebase_clients

MAX_PAGE_SIZE = 400


def normalized_search_fields(profile):
    return {
        "email_search": str(profile.get("email") or "").strip().casefold(),
        "full_name_search": str(profile.get("full_name") or "").strip().casefold(),
    }


def backfill_page(db, *, limit=200, cursor=None):
    if not 1 <= limit <= MAX_PAGE_SIZE:
        raise ValueError(f"limit must be between 1 and {MAX_PAGE_SIZE}")
    collection = db.collection("users")
    query = collection.order_by("__name__")
    if cursor:
        snapshot = collection.document(cursor).get()
        if not snapshot.exists:
            raise ValueError("cursor does not identify an existing user profile")
        query = query.start_after(snapshot)
    fetched = list(query.limit(limit + 1).stream())
    has_more = len(fetched) > limit
    docs = fetched[:limit]
    updates = []
    for doc in docs:
        fields = normalized_search_fields(doc.to_dict() or {})
        existing = doc.to_dict() or {}
        changed = {key: value for key, value in fields.items() if existing.get(key) != value}
        if changed:
            updates.append((doc.reference, changed))
    if updates:
        batch = db.batch()
        for reference, fields in updates:
            batch.update(reference, fields)
        batch.commit()
    return {"scanned": len(docs), "updated": len(updates),
            "next_cursor": docs[-1].id if has_more and docs else None}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, default=200)
    parser.add_argument("--cursor")
    args = parser.parse_args()
    _, db = _firebase_clients()
    result = backfill_page(db, limit=args.limit, cursor=args.cursor)
    print(f"scanned={result['scanned']} updated={result['updated']} next_cursor={result['next_cursor'] or 'complete'}")


if __name__ == "__main__":
    main()
