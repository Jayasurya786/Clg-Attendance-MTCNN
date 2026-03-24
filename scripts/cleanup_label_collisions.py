import os
import shutil
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FACES_DIR = os.path.join(ROOT, "faces")
ROLE_PREFIXES = ("student_", "staff_", "hod_", "users_")


def list_person_dirs(base_dir):
    if not os.path.isdir(base_dir):
        return []
    return sorted(
        [name for name in os.listdir(base_dir) if os.path.isdir(os.path.join(base_dir, name)) and not name.startswith("_")]
    )


def find_colliding_bare_labels(person_dirs):
    prefixed_by_base = {}
    bare_labels = set()

    for label in person_dirs:
        matched_prefix = None
        for prefix in ROLE_PREFIXES:
            if label.startswith(prefix):
                matched_prefix = prefix
                base = label[len(prefix) :].strip().lower()
                if base:
                    prefixed_by_base.setdefault(base, set()).add(label)
                break

        if matched_prefix is None:
            bare_labels.add(label)

    collisions = []
    for bare in sorted(bare_labels):
        key = bare.strip().lower()
        prefixed = sorted(prefixed_by_base.get(key, set()))
        if prefixed:
            collisions.append((bare, prefixed))
    return collisions


def move_to_quarantine(base_dir, collisions):
    if not collisions:
        return None, []

    timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    quarantine_root = os.path.join(base_dir, "_quarantine_collisions", timestamp)
    os.makedirs(quarantine_root, exist_ok=True)

    moved = []
    for bare, prefixed in collisions:
        src = os.path.join(base_dir, bare)
        if not os.path.isdir(src):
            continue
        dst = os.path.join(quarantine_root, bare)
        shutil.move(src, dst)
        moved.append((bare, prefixed, dst))

    return quarantine_root, moved


def main():
    person_dirs = list_person_dirs(FACES_DIR)
    collisions = find_colliding_bare_labels(person_dirs)

    if not collisions:
        print("[INFO] No label collisions found.")
        return 0

    print("[INFO] Found likely label collisions:")
    for bare, prefixed in collisions:
        print(f"  - bare '{bare}' conflicts with {prefixed}")

    quarantine_root, moved = move_to_quarantine(FACES_DIR, collisions)
    if not moved:
        print("[WARN] Nothing was moved.")
        return 1

    print(f"[INFO] Quarantined {len(moved)} colliding folder(s) to: {quarantine_root}")
    for bare, prefixed, dst in moved:
        print(f"  - moved '{bare}' -> {dst} (conflicts with {prefixed})")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
