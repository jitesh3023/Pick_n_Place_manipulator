"""Sequential, preview-only push selection. No motion client."""
from collections import Counter

from push_preview import ScreeningUnavailable, screen_path


def first_feasible(groups, index, options, *, contact_plan=None, drag_options=None):
    """Use only directions whose swept footprint passed the displacement check."""
    for mode in ("open", "closed", "single+", "single-", "top-drag", "tilted"):
        rejected = Counter()
        print(f"  Checking {mode}...", flush=True)
        shifts = drag_options if mode == "top-drag" and drag_options is not None else options
        for delta, before, after in shifts:
            dx, dy = delta*1000
            label = f"{mode} XY ({dx:+.1f}, {dy:+.1f}) mm, gap {before}->{after} mm"
            try:
                result = screen_path(groups, index, delta, mode)
            except ScreeningUnavailable as exc:
                print(f"  Screening stopped: {exc}")
                return None
            except ValueError as exc:
                result = str(exc)
            # A voxel hit by a pad at the intended contact is ambiguous.
            # Require a full MTC plan with explicit walls and depth neighbours.
            if (mode == "top-drag" and contact_plan and "<octomap>" in result
                    and "_finger_tip_link" in result
                    and any(f"during {phase} " in result for phase in ("approach", "top-drag", "withdrawal"))):
                print(f"  Checking intended pad contact with MTC: {result}")
                if contact_plan(mode, delta):
                    print(f"  Selected {label} after full contact planning.")
                    return mode, delta
            if "local waypoints passed static checks" in result:
                print(f"  Selected {label}: {result}")
                return mode, delta
            rejected[result] += 1
        for reason, count in rejected.items():
            print(f"    {count} blocked: {reason}")
    print("  No push passed screening. No motion requested.")
    return None
