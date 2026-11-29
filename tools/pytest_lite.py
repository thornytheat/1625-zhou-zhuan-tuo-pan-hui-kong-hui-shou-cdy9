"""极简 pytest 兼容运行器，仅用于本仓库在无 pytest 的环境里跑回归。

支持 conftest.py 夹具（含 scope）、tmp_path/monkeypatch 夹具、
pytest.raises、pytest.approx、参数化标记的子集。不是通用测试框架。
"""

import importlib.util
import inspect
import math
import shutil
import sys
import tempfile
import traceback
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))


class Approx:
    def __init__(self, expected, rel=1e-6, abs=1e-12):
        self.expected = expected
        self.rel = rel
        self.abs = abs

    def __eq__(self, actual):
        return abs(actual - self.expected) <= max(
            self.rel * max(abs(actual), abs(self.expected)), self.abs
        )

    def __repr__(self):
        return f"approx({self.expected!r})"


class Raises:
    def __init__(self, match=None):
        self.match = match
        self.value = None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        if exc is None:
            raise AssertionError("预期异常未抛出")
        self.value = exc
        if self.match and self.match not in str(exc):
            raise AssertionError(f"异常信息 {exc!s} 不匹配 {self.match!r}")
        return True


class MonkeyPatch:
    def __init__(self):
        self._undo = []

    def setattr(self, target, name, value):
        old = getattr(target, name)
        self._undo.append((target, name, old))
        setattr(target, name, value)

    def setenv(self, key, value):
        import os

        old = os.environ.get(key)
        self._undo.append(("env", key, old))
        os.environ[key] = value

    def undo(self):
        for target, name, old in reversed(self._undo):
            if target == "env":
                import os

                if old is None:
                    os.environ.pop(name, None)
                else:
                    os.environ[name] = old
            else:
                setattr(target, name, old)
        self._undo.clear()


def make_pytest():
    pytest = types.ModuleType("pytest")

    class _Mark:
        def __getattr__(self, name):
            def deco(*args, **kwargs):
                if args and callable(args[0]):
                    return args[0]

                def wrap(fn):
                    return fn

                return wrap

            return deco

    pytest.mark = _Mark()
    pytest.raises = lambda exc, match=None: Raises(match)
    pytest.approx = lambda expected, rel=1e-6, abs=1e-12: Approx(
        expected, rel, abs
    )
    pytest.fail = lambda msg="": (_ for _ in ()).throw(AssertionError(msg))
    return pytest


sys.modules["pytest"] = make_pytest()


class FixtureRegistry:
    def __init__(self):
        self.funcs = {}
        self.scopes = {}

    def fixture(self, scope="function", *args, **kwargs):
        # 同时支持 @pytest.fixture、@pytest.fixture()、@pytest.fixture(scope=...)
        if callable(scope):
            fn = scope
            fn._pytest_fixture = True
            fn._pytest_scope = "function"
            self.funcs[fn.__name__] = fn
            self.scopes[fn.__name__] = "function"
            return fn

        def deco(fn):
            fn._pytest_fixture = True
            fn._pytest_scope = scope
            self.funcs[fn.__name__] = fn
            self.scopes[fn.__name__] = scope
            return fn

        return deco


def load_module(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def resolve_fixtures(fn, registry, session_cache, tmp_root):
    sig = inspect.signature(fn)
    kwargs = {}
    for name in sig.parameters:
        kwargs[name] = build_fixture(name, registry, session_cache, tmp_root, set())
    return kwargs


def build_fixture(name, registry, session_cache, tmp_root, chain):
    scope = registry.scopes.get(name, "function")
    if scope == "session" and name in session_cache:
        return session_cache[name]
    if name == "tmp_path":
        path = Path(tempfile.mkdtemp(dir=tmp_root))
        session_cache[name] = path
        return path
    if name == "monkeypatch":
        mp = MonkeyPatch()
        session_cache[name] = mp
        return mp
    if name not in registry.funcs:
        raise KeyError(f"未知夹具 {name}")
    if name in chain:
        raise RuntimeError(f"夹具循环依赖: {name}")
    fn = registry.funcs[name]
    kwargs = {}
    for dep in inspect.signature(fn).parameters:
        kwargs[dep] = build_fixture(
            dep, registry, session_cache, tmp_root, chain | {name}
        )
    value = fn(**kwargs)
    if scope == "session":
        session_cache[name] = value
    return value

def main():
    registry = FixtureRegistry()
    # 注入 pytest.fixture
    sys.modules["pytest"].fixture = registry.fixture
    conftest_path = ROOT / "tests" / "conftest.py"
    load_module(conftest_path, "conftest")
    test_files = sorted((ROOT / "tests").glob("test_*.py"))
    only = sys.argv[1:]
    if only:
        test_files = [p for p in test_files if any(tag in p.name for tag in only)]
    passed = failed = 0
    failures = []
    tmp_root = ROOT / ".testtmp"
    tmp_root.mkdir(exist_ok=True)
    for path in test_files:
        try:
            module = load_module(path, f"tests.{path.stem}")
        except ModuleNotFoundError as exc:
            print(f"SKIP {path.name}（缺少依赖 {exc.name}）")
            continue
        for name, obj in list(vars(module).items()):
            if callable(obj) and getattr(obj, "_pytest_fixture", False):
                registry.funcs[name] = obj
                registry.scopes[name] = getattr(obj, "_pytest_scope", "function")
        for name, fn in sorted(vars(module).items()):
            if not name.startswith("test_") or not callable(fn):
                continue
            session_cache = {}
            try:
                kwargs = resolve_fixtures(fn, registry, session_cache, tmp_root)
                fn(**kwargs)
                passed += 1
                print(f"PASS {path.name}::{name}")
            except Exception:
                failed += 1
                failures.append((path.name, name, traceback.format_exc()))
                print(f"FAIL {path.name}::{name}")
            finally:
                if "monkeypatch" in session_cache:
                    session_cache["monkeypatch"].undo()
    shutil.rmtree(tmp_root, ignore_errors=True)
    print("\n".join("".join(f) for _, _, f in failures))
    print(f"\n{passed} passed, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
