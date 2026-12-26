"""Sequential, preview-only push selection. No motion client."""
from collections import Counter

from push_preview import ScreeningUnavailable, screen_path


def first_feasible(groups, index, options):
    """Use only directions whose swept footprint passed the displacement check."""
    for mode in ("open", "closed", "single+", "single-", "top-drag", "tilted"):
        rejected = Counter()
        print(f"  Checking {mode}...", flush=True)
        for delta, before, after in options:
            dx, dy = delta*1000
            label = f"{mode} XY ({dx:+.1f}, {dy:+.1f}) mm, gap {before}->{after} mm"
            try:
                result = screen_path(groups, index, delta, mode)
            except ScreeningUnavailable as exc:
                print(f"  Screening stopped: {exc}")
                return None
            except ValueError as exc:
                result = str(exc)
            if "local waypoints passed static checks" in result:
                print(f"  Selected {label}: {result}")
                return mode, delta
            rejected[result] += 1
        for reason, count in rejected.items():
            print(f"    {count} blocked: {reason}")
    print("  No push passed screening. No motion requested.")
    return None
