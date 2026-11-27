import json
import threading

import cache


def test_roundtrip_and_missing():
    assert cache.read_json("nope") is None
    cache.write_json("k", {"a": "한글", "n": 1})
    assert cache.read_json("k") == {"a": "한글", "n": 1}


def test_write_leaves_no_temp_files():
    for i in range(5):
        cache.write_json("k", {"i": i})
    assert [p.name for p in cache.CACHE_DIR.iterdir()] == ["k.json"]


def test_failed_write_keeps_previous_value():
    cache.write_json("k", {"ok": True})
    try:
        cache.write_json("k", {"bad": object()})  # JSON으로 못 바꾸는 값
    except TypeError:
        pass
    assert cache.read_json("k") == {"ok": True}
    assert [p.name for p in cache.CACHE_DIR.iterdir()] == ["k.json"]


def test_concurrent_readers_never_see_partial_file():
    big = {"items": list(range(20000))}
    cache.write_json("k", big)
    errors = []
    stop = threading.Event()

    def reader():
        while not stop.is_set():
            try:
                raw = (cache.CACHE_DIR / "k.json").read_text(encoding="utf-8")
            except PermissionError:
                continue  # Windows: 교체 순간의 열기 충돌 (Linux에선 없음)
            try:
                json.loads(raw)
            except ValueError as e:
                errors.append(e)

    t = threading.Thread(target=reader)
    t.start()
    for _ in range(20):
        try:
            cache.write_json("k", big)
        except PermissionError:
            pass  # Windows: 읽는 중인 파일은 교체가 막힐 수 있음
    stop.set()
    t.join()
    assert errors == []
