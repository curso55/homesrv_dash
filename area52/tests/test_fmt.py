from backend.fmt import duration, mbit, pct, rate, size


def test_size():
    assert size(512) == "512 B"
    assert size(31_200_000_000) == "31.2 GB"
    assert size(1_500_000) == "1.5 MB"


def test_pct():
    assert pct(43.5) == "44%"
    assert pct(0) == "0%"


def test_rate():
    assert rate(512) == "512 B/s"
    assert rate(12_400_000) == "12.4 MB/s"
    assert rate(3_000_000_000_000) == "3000.0 GB/s"


def test_mbit():
    assert mbit(51_500_000) == "412 Mb/s"


def test_duration():
    assert duration(7 * 60) == "7m"
    assert duration(5 * 3600 + 12 * 60) == "5h 12m"
    assert duration(6 * 86400 + 3 * 3600 + 59) == "6d 3h"
