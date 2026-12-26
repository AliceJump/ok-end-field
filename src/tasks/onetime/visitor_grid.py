"""720P visitor-record row, scrollbar, and activity-icon detection."""

import itertools

import cv2
import numpy as np


def detect_visitor_rows(frame, collapsed_template, expanded_template, threshold=0.93):
    if frame is None or frame.shape[:2] != (720, 1280):
        return []
    region = frame[102:622, 1175:1207]
    candidates = []
    for state, template in (("collapsed", collapsed_template), ("expanded", expanded_template)):
        if template is None or region.shape[0] < template.shape[0] or region.shape[1] < template.shape[1]:
            continue
        result = cv2.matchTemplate(region, template, cv2.TM_CCOEFF_NORMED)
        for y in range(result.shape[0]):
            x = int(np.argmax(result[y]))
            confidence = float(result[y, x])
            if confidence >= threshold:
                candidates.append((confidence, state, 1175 + x, 102 + y, template.shape[1], template.shape[0]))
    selected = []
    for item in sorted(candidates, reverse=True):
        center = item[3] + item[5] // 2
        if all(abs(center - previous["arrow_y"]) > 16 for previous in selected):
            top = center - 50
            selected.append(
                {
                    "state": item[1],
                    "arrow_x": item[2] + item[4] // 2,
                    "arrow_y": center,
                    "top": top,
                    "bottom": top + 96,
                    "confidence": round(item[0], 4),
                    "fully_visible": top >= 102 and top + 96 <= 622,
                }
            )
    return sorted(selected, key=lambda item: item["arrow_y"])


def safe_work_rows(rows, at_bottom):
    """Leave lower rows as overlap unless the actual scrollbar is at bottom."""
    return [row for row in rows if row["fully_visible"] and (at_bottom or row["arrow_y"] <= 420)]


def suspicious_visitor_row_gaps(rows, max_gap=115):
    """Return large gaps between adjacent, fully visible collapsed rows.

    Indices refer to the input sequence; rows are examined in arrow-y order.
    Partially visible and expanded rows are retained as boundaries, never skipped.
    """
    ordered = sorted(enumerate(rows), key=lambda item: item[1]["arrow_y"])
    gaps = []
    for (first_index, first), (second_index, second) in itertools.pairwise(ordered):
        distance = second["arrow_y"] - first["arrow_y"]
        if (
            first["fully_visible"]
            and second["fully_visible"]
            and first["state"] == second["state"] == "collapsed"
            and distance > max_gap
        ):
            gaps.append(
                {
                    "first_index": first_index,
                    "second_index": second_index,
                    "first_y": first["arrow_y"],
                    "second_y": second["arrow_y"],
                    "distance": distance,
                }
            )
    return gaps


def detect_disconnected_visitor_rows(boxes, rows):
    """Locate arrowless unavailable cards from exact 720P OCR and row geometry.

    Only a complete exact label in the name column is accepted. Card positions
    are inferred from collapsed arrow rows on the same 103-pixel lattice;
    expanded rows between the anchor and candidate make the result uncertain.
    Returned pseudo arrow_y is geometry only: never click or expand these rows.
    A clipped card may be returned with fully_visible=False.
    """
    anchors = [row for row in rows if row.get("state") == "collapsed"]
    detected = []
    for box in boxes or ():
        if getattr(box, "confidence", 0) < 0.8 or str(getattr(box, "name", "")).strip() not in (
            "账号已失联",
            "帳號已失聯",
        ):
            continue
        x, y = box.x, box.y
        width, height = box.width, box.height
        if not (
            130 <= x <= 155
            and 0 < width <= 180
            and 0 < height <= 30
            and x + width <= 320
            and y >= 102
            and y + height <= 622
        ):
            continue
        text_center = y + height / 2
        proposals = []
        for anchor in anchors:
            base = anchor["arrow_y"]
            step = round((text_center - base) / 103)
            if step == 0:
                continue
            center = base + 103 * step
            if abs(center - text_center) > 10 or not 102 <= center < 622:
                continue
            if any(
                row.get("state") == "expanded" and min(base, center) < row["arrow_y"] < max(base, center)
                for row in rows
            ):
                continue
            proposals.append(center)
        if not proposals or max(proposals) - min(proposals) > 4:
            continue
        center = round(sum(proposals) / len(proposals))
        top, bottom = center - 50, center + 46
        if any(abs(center - row["arrow_y"]) < 90 for row in rows):
            continue
        if any(abs(center - row["arrow_y"]) < 90 for row in detected):
            continue
        detected.append(
            {
                "state": "disconnected",
                "arrow_y": center,
                "top": top,
                "bottom": bottom,
                "fully_visible": top >= 102 and bottom <= 622,
                "text": str(box.name).strip(),
            }
        )
    return sorted(detected, key=lambda row: row["arrow_y"])


def unexplained_visitor_row_gaps(rows, disconnected_rows, max_gap=115):
    """Return original gaps not fully filled by disconnected-card evidence.

    This only evaluates gaps between detected collapsed arrow rows; callers
    must separately check page edges, independent card boundaries and overlap.
    """
    original = suspicious_visitor_row_gaps(rows, max_gap)
    unexplained = []
    for gap in original:
        centers = sorted(
            row["arrow_y"]
            for row in disconnected_rows
            if row.get("state") == "disconnected"
            and row.get("fully_visible")
            and gap["first_y"] < row["arrow_y"] < gap["second_y"]
        )
        points = [gap["first_y"], *centers, gap["second_y"]]
        if not centers or any(not 90 <= b - a <= max_gap for a, b in itertools.pairwise(points)):
            unexplained.append(gap)
    return unexplained


def match_visitor_page_overlap(previous_candidates, next_candidates):
    """Find unique order-preserving row matches from previous to next page.

    Each input is a sequence of candidate-string collections. Return a dict with
    status (matched, missing, order_conflict, or ambiguous), matches (next-page
    indices only when unique), missing (previous indices with no intersection),
    and ambiguous (previous index to viable next indices). Empty candidate sets
    match nothing; an empty previous page has one valid, empty matching.
    """
    previous = [set(candidates) for candidates in previous_candidates]
    following = [set(candidates) for candidates in next_candidates]
    possible = [[j for j, current in enumerate(following) if identities & current] for identities in previous]
    missing = [i for i, choices in enumerate(possible) if not choices]
    if missing:
        return {"status": "missing", "matches": None, "missing": missing, "ambiguous": {}}

    # Forward and backward reachable positions identify every edge belonging to
    # some complete, strictly increasing matching without enumerating matchings.
    forward = []
    for choices in possible:
        prior = forward[-1] if forward else None
        forward.append({j for j in choices if prior is None or any(k < j for k in prior)})
    backward = [set() for _ in possible]
    for i in range(len(possible) - 1, -1, -1):
        later = backward[i + 1] if i + 1 < len(possible) else None
        backward[i] = {j for j in possible[i] if later is None or any(j < k for k in later)}
    viable = [sorted(before & after) for before, after in zip(forward, backward, strict=False)]
    if any(not choices for choices in viable):
        return {"status": "order_conflict", "matches": None, "missing": [], "ambiguous": {}}
    ambiguous = {i: choices for i, choices in enumerate(viable) if len(choices) > 1}
    if ambiguous:
        return {"status": "ambiguous", "matches": None, "missing": [], "ambiguous": ambiguous}
    return {"status": "matched", "matches": [choices[0] for choices in viable], "missing": [], "ambiguous": {}}


def check_visitor_card_boundaries(frame, rows):
    """Compare independent bright card segments with detected arrow centers.

    Segment top is inclusive and bottom exclusive. Only 90-98 pixel segments
    that do not touch the scan limits are complete; edge segments are clipped.
    Arrow indices refer to rows as supplied. An invalid frame returns None.
    """
    if frame is None or frame.shape[:2] != (720, 1280):
        return None
    gray = cv2.cvtColor(frame[102:622, 1210:1235], cv2.COLOR_BGR2GRAY)
    bright = np.median(gray, axis=1) >= 45
    changes = np.diff(np.r_[False, bright, False].astype(np.int8))
    starts = np.flatnonzero(changes == 1) + 102
    ends = np.flatnonzero(changes == -1) + 102
    segments, mismatches = [], []
    for start, end in zip(starts, ends, strict=False):
        start, end = int(start), int(end)
        if end - start < 5:
            continue
        kind = "clipped" if start <= 104 or end >= 620 else "complete" if 90 <= end - start <= 98 else "irregular"
        arrow_indices = [i for i, row in enumerate(rows) if start <= row["arrow_y"] < end]
        segment = {"top": start, "bottom": end, "kind": kind, "arrow_indices": arrow_indices}
        segments.append(segment)
        if kind == "complete" and len(arrow_indices) != 1:
            mismatches.append(
                {"type": "card_arrow_count", "segment_index": len(segments) - 1, "arrow_indices": arrow_indices}
            )
        elif kind == "irregular":
            mismatches.append({"type": "irregular_segment", "segment_index": len(segments) - 1})
    for i, row in enumerate(rows):
        if row["fully_visible"] and not any(
            segment["kind"] == "complete" and i in segment["arrow_indices"] for segment in segments
        ):
            mismatches.append({"type": "arrow_without_complete_card", "arrow_index": i})
    return {"segments": segments, "mismatches": mismatches}


def visitor_scrollbar(frame):
    """Return observed scrollbar position, or None when its handle is absent."""
    if frame is None or frame.shape[:2] != (720, 1280):
        return None
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    bright = np.any(gray[97:622, 1251:1254] > 160, axis=1)
    positions = np.flatnonzero(bright) + 97
    runs = []
    for y in positions:
        if runs and y - runs[-1][-1] <= 2:
            runs[-1].append(int(y))
        else:
            runs.append([int(y)])
    runs = [run for run in runs if len(run) >= 8]
    if not runs:
        return None
    handle = max(runs, key=len)
    return {"top": handle[0], "bottom": handle[-1], "at_top": handle[0] <= 103, "at_bottom": handle[-1] >= 619}


def expanded_detail_bottom(frame, start, next_top=None, scrollbar=None):
    """Return a visible detail boundary; unknown or clipped details return None."""
    if frame is None or frame.shape[:2] != (720, 1280):
        return None
    start = int(start)
    if next_top is not None:
        end = min(622, int(next_top))
        return end if end - start >= 26 else None
    # For the last record, require both a visible panel-to-background edge and
    # either a bottom-position scrollbar or an absent scrollbar (short list).
    if scrollbar is not None and not scrollbar.get("at_bottom"):
        return None
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    for y in range(max(102, start + 26), 618):
        before = float(np.median(gray[max(start, y - 8) : y, 47:65]))
        after = float(np.median(gray[y : y + 4, 47:65]))
        if before >= 20 and after <= 10:
            return y
    return None


def exchange_icon_match(frame, top, bottom, template):
    """Return {score, x, y} for the best valid candidate, or None if uncertain.

    Coordinates are the absolute top-left of the template. When every shape
    score is below 0.65, return the best score and its location for rejection.
    A high shape score with no qualifying purple candidate returns None.
    """
    if frame is None or template is None or frame.shape[:2] != (720, 1280):
        return None
    top, bottom = max(102, int(top)), min(622, int(bottom))
    region = frame[top:bottom, 108:138]
    if region.shape[0] < template.shape[0] or region.shape[1] < template.shape[1]:
        return None
    matches = cv2.matchTemplate(region, template, cv2.TM_CCOEFF_NORMED)
    _, score, _, location = cv2.minMaxLoc(matches)
    if score < 0.65:
        return {"score": float(score), "x": 108 + location[0], "y": top + location[1]}
    hsv = cv2.cvtColor(region, cv2.COLOR_BGR2HSV)
    purple = ((hsv[:, :, 0] >= 115) & (hsv[:, :, 0] <= 145) & (hsv[:, :, 1] >= 60) & (hsv[:, :, 2] >= 80)).astype(
        np.uint8
    )
    integral = cv2.integral(purple)
    height, width = template.shape[:2]
    counts = (
        integral[height:, width:]
        - integral[:-height, width:]
        - integral[height:, :-width]
        + integral[:-height, :-width]
    )
    valid = (matches >= 0.65) & (counts >= 30)
    if not np.any(valid):
        return None
    scores = np.where(valid, matches, -np.inf)
    y, x = np.unravel_index(int(np.argmax(scores)), scores.shape)
    return {"score": float(matches[y, x]), "x": 108 + int(x), "y": top + int(y)}


def exchange_icon_score(frame, top, bottom, template):
    """Compatibility wrapper returning the match score, or None."""
    match = exchange_icon_match(frame, top, bottom, template)
    return None if match is None else match["score"]
