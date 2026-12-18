"""Mutation testing: swap in a deliberately-buggy copy of policy.py and see how
many of the examiner's holdout checks (checks/test_examiner_halden_trail.py)
catch it. A check set that catches none of these is telling us something."""
import importlib
import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

MUTANTS_DIR = Path(__file__).resolve().parent / "mutants"
TEST_FILE = Path(__file__).resolve().parent / "test_examiner_halden_trail.py"


def load_module_from_path(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def run_examiner_tests_against(policy_module):
    # Make "products.halden_trail.policy" resolve to the given module before the
    # examiner test file's `from products.halden_trail.policy import ...` runs.
    sys.modules["products.halden_trail.policy"] = policy_module
    for mod_name in ("checks.test_examiner_halden_trail", "test_examiner_halden_trail"):
        sys.modules.pop(mod_name, None)
    test_mod = load_module_from_path("test_examiner_halden_trail_dynamic", TEST_FILE)

    passed, failed = [], []
    for name in dir(test_mod):
        if name.startswith("test_"):
            fn = getattr(test_mod, name)
            try:
                fn()
                passed.append(name)
            except AssertionError:
                failed.append(name)
            except Exception as e:  # noqa: BLE001
                failed.append(f"{name} (error: {e})")
    return passed, failed


def main():
    real = load_module_from_path("policy_real", ROOT / "products" / "halden_trail" / "policy.py")
    p, f = run_examiner_tests_against(real)
    print(f"[baseline/real policy]            {len(p)} passed, {len(f)} failed")
    assert not f, f"real policy should pass every check, but failed: {f}"

    for mutant_path in sorted(MUTANTS_DIR.glob("mutant_*.py")):
        if mutant_path.name == "mutant_base.py":
            continue
        mutant = load_module_from_path(f"mutant_{mutant_path.stem}", mutant_path)
        p, f = run_examiner_tests_against(mutant)
        status = "CAUGHT" if f else "MISSED"
        print(f"[{mutant_path.stem:28s}]   {len(p)} passed, {len(f)} failed  -> {status}")
        if f:
            print(f"    caught by: {', '.join(f[:6])}{' ...' if len(f) > 6 else ''}")


if __name__ == "__main__":
    main()
