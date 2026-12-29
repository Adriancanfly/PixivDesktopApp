"""Backend services shared by the source downloaders.

This module deliberately contains no UI dependencies.  Perceptual hashes only
create review candidates; exact identities are the only identities that can
cause an automatic skip or deletion.
"""

from pathlib import Path
import os
import time

from image_utils import HashIndex, compute_image_hashes, hamming_hex


def _config_get(config, key, default=None):
    if config is None:
        return default
    if hasattr(config, "get"):
        return config.get(key, default)
    if isinstance(config, dict):
        return config.get(key, default)
    return default


def get_auto_skip(config) -> bool:
    value = _config_get(config, "auto_skip_exact_duplicates", True)
    if isinstance(value, str):
        return value.strip().lower() not in {"", "0", "false", "no", "off"}
    return bool(value)


def _normalize_links(links):
    normalized = []
    seen = set()
    for link in links or []:
        link_type = str(link.get("link_type") or link.get("external_type") or "").strip()
        external_id = str(link.get("external_id") or "").strip()
        if not link_type or not external_id or (link_type, external_id) in seen:
            continue
        seen.add((link_type, external_id))
        normalized.append(
            {
                "link_type": link_type,
                "external_id": external_id,
                "url": str(link.get("url") or ""),
            }
        )
    return normalized


def resolve_work_links(db, provider, illust) -> list[dict]:
    """Return normalized work links without writing them to the database.

    Download helpers need the links for the exact-duplicate precheck, which
    runs before the artwork row exists.  With foreign keys enabled the
    actual ``work_links`` write must happen after ``upsert_illust``.
    """
    source = provider.source_id
    illust_id = int(illust["illust_id"])
    try:
        links = _normalize_links(provider.get_work_links(illust))
    except Exception:
        return db.get_work_links(source, illust_id)
    if not links:
        return db.get_work_links(source, illust_id)

    return links


def record_work_links_for(db, provider, illust, links=None) -> list[dict]:
    source = provider.source_id
    illust_id = int(illust["illust_id"])
    if links is None:
        links = resolve_work_links(db, provider, illust)
        if not links:
            return db.get_work_links(source, illust_id)
    db.record_work_links(source, illust_id, links)
    return links


def _kept_ref_from_suppression(suppression):
    if not suppression or suppression.get("kept_source") is None:
        return None
    return {
        "source": suppression["kept_source"],
        "illust_id": int(suppression["kept_illust_id"]),
        "page_index": int(suppression["kept_page_index"]),
    }


def precheck_exact_duplicate(db, source, illust, links, config) -> dict | None:
    if not get_auto_skip(config):
        return None

    illust_id = int(illust["illust_id"])
    if int(illust.get("page_count", 1) or 1) > 1:
        return None
    links = _normalize_links(links)
    suppression = db.find_suppression(source, illust_id, 0, links=links)
    if suppression:
        return {
            "action": "skip",
            "reason": "suppressed",
            "kept": _kept_ref_from_suppression(suppression),
        }

    for link in links:
        hits = db.find_works_by_link(
            link["link_type"],
            link["external_id"],
            exclude_source=source,
            exclude_illust_id=illust_id,
        )
        # Several works can share one external link (for example a Pixiv
        # artwork and a booru mirror).  Only a single-page existing work is
        # an eligible "kept" target, so inspect every hit instead of only
        # the first one.
        for hit in hits:
            hit_detail = None
            try:
                hit_detail = db.get_illust_detail(
                    int(hit["illust_id"]), source=hit["source"]
                )
            except Exception:
                pass
            hit_page_count = hit.get("page_count")
            if hit_page_count is None and hit_detail:
                hit_page_count = hit_detail.get("page_count", 1)
            if int(hit_page_count or 1) > 1:
                continue
            kept = {
                "source": hit["source"],
                "illust_id": int(hit["illust_id"]),
                "page_index": 0,
            }
            db.record_suppression(
                source,
                illust_id,
                0,
                "exact_link",
                kept_ref=kept,
                links=links,
            )
            return {"action": "skip", "reason": "linked", "kept": kept}
    return None


def rebuild_scan_pairs(
    db, threshold=8, aspect_tolerance=0.10, stop_check=None
) -> int:
    """Recompute review-only pHash candidates for every hashed image.

    Changing the threshold in the review page previously only filtered the
    groups that already existed.  This rebuilds the candidate set from all
    stored hashes so a higher (or lower) threshold actually takes effect.
    Perceptual similarity only creates review candidates; it never skips or
    deletes anything.  Similarity is only compared across different sources:
    images from the same site are usually variants, and a site's own download
    path already avoids saving the same artwork twice.
    """
    try:
        threshold = int(threshold)
    except (TypeError, ValueError):
        threshold = 8
    threshold = max(0, threshold)
    records = [row for row in db.get_image_hashes() if row.get("phash")]
    if len(records) < 2:
        return 0

    by_source = {}
    for record in records:
        by_source.setdefault(str(record["source"]), []).append(record)
    sources = sorted(by_source)
    if len(sources) < 2:
        return 0

    indexes = {}
    seen_pairs = set()
    added = 0
    for left_index, left_source in enumerate(sources):
        if stop_check and stop_check():
            break
        left_records = by_source[left_source]
        for right_source in sources[left_index + 1:]:
            if stop_check and stop_check():
                break
            right_index = indexes.get(right_source)
            if right_index is None:
                right_index = HashIndex(by_source[right_source])
                indexes[right_source] = right_index
            for record in left_records:
                if stop_check and stop_check():
                    break
                current = (
                    left_source,
                    int(record["illust_id"]),
                    int(record["page_index"]),
                )
                hits = right_index.query(
                    record["phash"],
                    float(record.get("aspect") or 0),
                    threshold=threshold,
                    aspect_tolerance=aspect_tolerance,
                )
                for other, distance, aspect_delta in hits:
                    candidate = (
                        str(other["source"]),
                        int(other["illust_id"]),
                        int(other["page_index"]),
                    )
                    if candidate[0] == current[0] or candidate == current:
                        continue
                    pair_key = tuple(sorted((current, candidate)))
                    if pair_key in seen_pairs:
                        continue
                    seen_pairs.add(pair_key)
                    db.add_duplicate_pair(
                        {"source": current[0], "illust_id": current[1],
                         "page_index": current[2]},
                        {"source": candidate[0], "illust_id": candidate[1],
                         "page_index": candidate[2]},
                        distance,
                        aspect_delta,
                        reason="hash_similar",
                        origin="scan",
                    )
                    added += 1
    return added


def is_page_suppressed(db, source, illust_id, page_index, links=None, sha256="") -> bool:
    return bool(
        db.find_suppression(
            source, int(illust_id), int(page_index), links=links, sha256=sha256
        )
    )


def record_exact_link_pair(db, source, illust_id, page_index, kept, links):
    """Record exact-link candidates when automatic skipping is disabled.

    ``kept`` may be omitted by callers that want this helper to resolve all
    linked local works itself.
    """
    current = {
        "source": source,
        "illust_id": int(illust_id),
        "page_index": int(page_index),
    }
    refs = [kept] if kept else []
    if not refs:
        for link in _normalize_links(links):
            refs.extend(
                {
                    "source": hit["source"],
                    "illust_id": int(hit["illust_id"]),
                    "page_index": 0,
                }
                for hit in db.find_works_by_link(
                    link["link_type"],
                    link["external_id"],
                    exclude_source=source,
                    exclude_illust_id=int(illust_id),
                )
            )
    seen = set()
    for ref in refs:
        key = (str(ref["source"]), int(ref["illust_id"]), int(ref.get("page_index", 0)))
        if (
            key[0] == str(source)
            or key == (source, int(illust_id), int(page_index))
            or key in seen
        ):
            continue
        seen.add(key)
        db.add_duplicate_pair(
            current,
            {
                "source": key[0],
                "illust_id": key[1],
                "page_index": key[2],
            },
            distance=0,
            aspect_delta=0.0,
            reason="exact_link",
            origin="download",
            fresh=current,
        )


def register_saved_image(db, source, illust_id, page_index, file_path, config=None) -> dict:
    """Hash a saved image and record review-only similarity candidates."""
    illust_id = int(illust_id)
    page_index = int(page_index)
    image_hash = compute_image_hashes(file_path)
    if not image_hash:
        return {"deleted": False, "hash": None, "matches": []}

    # Downloaders normally create the images row immediately before calling
    # this function.  Keeping this small fallback makes the service safe to
    # call for an already-known work from repair/import code as well.
    try:
        detail = db.get_illust_detail(illust_id, source=source)
        image_rows = (detail or {}).get("images", [])
        if not any(
            int(row.get("page_index", -1)) == page_index for row in image_rows
        ):
            db.upsert_image(
                illust_id,
                page_index,
                str(file_path),
                "",
                image_hash["width"],
                image_hash["height"],
                Path(file_path).stat().st_size,
                source=source,
            )
    except Exception:
        pass

    db.upsert_image_hash(source, illust_id, page_index, image_hash)
    links = []
    try:
        links = db.get_work_links(source, illust_id)
    except Exception:
        pass

    if get_auto_skip(config) and is_page_suppressed(
        db, source, illust_id, page_index, links=links, sha256=image_hash["sha256"]
    ):
        try:
            os.remove(str(file_path))
        except FileNotFoundError:
            pass
        except OSError:
            return {
                "deleted": False,
                "delete_failed": True,
                "hash": image_hash,
                "matches": [],
            }
        db.delete_image_row(source, illust_id, page_index)
        return {"deleted": True}

    self_ref = {
        "source": source,
        "illust_id": illust_id,
        "page_index": page_index,
    }
    records = [
        row
        for row in db.get_image_hashes()
        if row.get("phash")
        and str(row.get("source")) != str(source)
    ]
    threshold = _config_get(config, "dedup_phash_threshold", 8)
    try:
        threshold = int(threshold)
    except (TypeError, ValueError):
        threshold = 8
    matches = HashIndex(records).query(
        image_hash["phash"],
        image_hash["aspect"],
        threshold=threshold,
    ) if records else []
    # JPEG/PNG transcoding can perturb the DCT bits enough to miss the
    # bounded pHash index even when the gradient structure is unchanged.
    # dHash remains a review-only fallback; it can never trigger deletion or
    # skipping.
    matched_keys = {
        (
            str(record["source"]),
            int(record["illust_id"]),
            int(record["page_index"]),
        )
        for record, _distance, _aspect_delta in matches
    }
    if image_hash.get("dhash"):
        for record in records:
            key = (
                str(record["source"]),
                int(record["illust_id"]),
                int(record["page_index"]),
            )
            if key in matched_keys or not record.get("dhash"):
                continue
            aspect = float(record.get("aspect") or 0)
            aspect_delta = (
                abs(aspect - image_hash["aspect"]) / max(aspect, image_hash["aspect"])
                if aspect > 0 and image_hash["aspect"] > 0
                else 1.0
            )
            if (
                aspect_delta <= 0.10
                and hamming_hex(image_hash["dhash"], record["dhash"]) <= threshold
            ):
                matches.append(
                    (
                        record,
                        hamming_hex(image_hash["dhash"], record["dhash"]),
                        aspect_delta,
                    )
                )
    for record, distance, aspect_delta in matches:
        other_ref = {
            "source": record["source"],
            "illust_id": int(record["illust_id"]),
            "page_index": int(record["page_index"]),
        }
        db.add_duplicate_pair(
            self_ref,
            other_ref,
            distance,
            aspect_delta,
            "hash_similar",
            "download",
            fresh=self_ref,
        )
    return {
        "deleted": False,
        "hash": image_hash,
        "matches": [
            {
                "record": record,
                "distance": distance,
                "aspect_delta": aspect_delta,
            }
            for record, distance, aspect_delta in matches
        ],
    }


def _artist_needs_links(db, source, artist_id) -> bool:
    rows = db.artists_needing_links(source, cooldown_hours=24)
    if any(int(row["artist_id"]) == int(artist_id) for row in rows):
        return True
    # An artist inserted by an older database or a lightweight test double may
    # not appear in artists_needing_links until it has been checked once.
    try:
        return not db.artist_exists(source, artist_id)
    except Exception:
        return not db.get_artist_links(source, artist_id)


def record_artist_links_for_work(
    db, provider, artist_id, artist_name, artist_account, force=False
) -> list[dict]:
    source = provider.source_id
    artist_id = int(artist_id or 0)
    if not artist_id:
        return []
    if not force and not _artist_needs_links(db, source, artist_id):
        return db.get_artist_links(source, artist_id)

    try:
        links = _normalize_links(
            provider.resolve_artist_links(artist_id, artist_name, artist_account)
        )
        db.record_artist_links(source, artist_id, links)
    except Exception:
        links = db.get_artist_links(source, artist_id)
    finally:
        # Mark failures checked too, preventing a failed remote lookup from
        # becoming a request storm during a bulk download.
        db.mark_artist_links_checked(source, artist_id)
    return links


def resolve_artist_links_for_illust(db, provider, illust, delay=0.25):
    artist_id = int(illust.get("artist_id", 0) or 0)
    if not artist_id:
        return []
    if delay and delay > 0 and _artist_needs_links(db, provider.source_id, artist_id):
        time.sleep(delay)
    return record_artist_links_for_work(
        db,
        provider,
        artist_id,
        illust.get("artist_name", ""),
        illust.get("artist_account", ""),
    )


def delete_duplicate_image(
    db, source, illust_id, page_index, kept_ref, reason, links=None
) -> list[str]:
    illust_id = int(illust_id)
    page_index = int(page_index)
    detail = db.get_illust_detail(illust_id, source=source)
    image_row = None
    if detail:
        image_row = next(
            (
                image
                for image in detail.get("images", [])
                if int(image.get("page_index", -1)) == page_index
            ),
            None,
        )
    hash_row = db.get_image_hash(source, illust_id, page_index)
    if links is None:
        links = db.get_work_links(source, illust_id)

    deleted_files = []
    if image_row and image_row.get("file_path"):
        file_path = str(image_row["file_path"])
        try:
            os.remove(file_path)
            deleted_files.append(file_path)
        except FileNotFoundError:
            # Already absent is a successful final state, but it is not a
            # path deleted by this call and is therefore not returned.
            pass
        except OSError:
            return deleted_files
    db.record_suppression(
        source,
        illust_id,
        page_index,
        reason,
        kept_ref=kept_ref,
        sha256=(hash_row or {}).get("sha256", ""),
        phash=(hash_row or {}).get("phash", ""),
        links=links,
    )
    db.delete_image_row(source, illust_id, page_index)
    db.delete_work_if_empty(source, illust_id)

    conn = db._conn()
    source = str(source)
    rows = conn.execute(
        """
        SELECT id FROM duplicate_pairs
        WHERE status='pending' AND (
            (source_a=? AND illust_a=? AND page_a=?) OR
            (source_b=? AND illust_b=? AND page_b=?)
        )
        """,
        (source, illust_id, page_index, source, illust_id, page_index),
    ).fetchall()
    for row in rows:
        conn.execute(
            "UPDATE duplicate_pairs SET status='resolved' WHERE id=?",
            (int(row["id"]),),
        )
    conn.commit()
    return deleted_files
