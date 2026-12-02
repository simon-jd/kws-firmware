"""Dataset fetch: archives are checked against the docs/versions.md sha256 values and the extraction against the
archive before the data counts as present. Uses small local archives (no network)."""

import hashlib
import io
import re
import tarfile

import pytest

from kws import data


def _tgz(path, files):
    with tarfile.open(path, "w:gz") as t:
        for name, body in files.items():
            ti = tarfile.TarInfo(f"./{name}")
            ti.size = len(body)
            t.addfile(ti, io.BytesIO(body))
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture
def fake(tmp_path, monkeypatch):
    """data/ under tmp_path with two small archives already in data/dl (so fetch does not download)."""
    root = tmp_path / "data"
    (root / "dl").mkdir(parents=True)
    main = {"testing_list.txt": b"yes/a_nohash_0.wav\n", "validation_list.txt": b"", "yes/a_nohash_0.wav": b"x" * 64,
            "_background_noise_/n.wav": b"n" * 32}
    test = {"yes/b_nohash_0.wav": b"y" * 64}
    sums = {"speech_commands_v0.02": _tgz(root / "dl/speech_commands_v0.02.tar.gz", main),
            "speech_commands_test_set_v0.02": _tgz(root / "dl/speech_commands_test_set_v0.02.tar.gz", test)}
    monkeypatch.setattr(data, "DATA", root)
    monkeypatch.setattr(data, "DL", root / "dl")
    monkeypatch.setattr(data, "MAIN", root / "speech_commands_v0.02")
    monkeypatch.setattr(data, "TEST", root / "speech_commands_test_set_v0.02")
    monkeypatch.setattr(data, "ARCHIVES", sums)
    return root


def test_archive_sums_match_versions_md():
    versions = (data.ROOT / "docs/versions.md").read_text()
    for name, sha in data.ARCHIVES.items():
        assert re.search(rf"`{re.escape(name)}\.tar\.gz` sha256 `{sha}`", versions), name


def test_fetch_extracts_and_verifies(fake):
    assert not data.have_data()
    data.fetch(download=False)
    assert (fake / "speech_commands_v0.02/yes/a_nohash_0.wav").read_bytes() == b"x" * 64
    assert (fake / "speech_commands_test_set_v0.02/yes/b_nohash_0.wav").is_file()
    assert data.have_data()
    assert not list(fake.glob(".*extract*"))


def test_fetch_rejects_wrong_checksum(fake, monkeypatch):
    monkeypatch.setitem(data.ARCHIVES, "speech_commands_v0.02", "0" * 64)
    with pytest.raises(RuntimeError, match="sha256"):
        data.fetch(download=False)
    assert not (fake / "speech_commands_v0.02").exists()
    assert not data.have_data()


def test_truncated_extraction_is_not_data(fake):
    """A directory that exists but misses a file (e.g. an interrupted manual extraction) is neither used nor
    overwritten: fetch stops and have_data() stays false."""
    (fake / "speech_commands_v0.02/yes").mkdir(parents=True)
    (fake / "speech_commands_v0.02/testing_list.txt").write_bytes(b"yes/a_nohash_0.wav\n")
    (fake / "speech_commands_test_set_v0.02/yes").mkdir(parents=True)
    assert not data.have_data()
    with pytest.raises(RuntimeError, match="missing or truncated"):
        data.fetch(download=False)
    assert not data.have_data()
    with pytest.raises(RuntimeError, match="kws.data fetch"):
        data.test_list()


def test_existing_complete_extraction_is_adopted(fake):
    """An extraction made by hand from the same archive is verified file by file and then used as is."""
    with tarfile.open(fake / "dl/speech_commands_v0.02.tar.gz") as t:
        t.extractall(fake / "speech_commands_v0.02", filter="data")
    data.fetch(download=False)
    assert data.have_data()


def test_refetch_drops_marker_when_a_file_is_missing(fake):
    """fetch() deletes the verified marker before it re-checks the extraction. A dataset that later loses a file
    must stop counting as present when that re-check fails, including when the re-fetch itself stops."""
    data.fetch(download=False)
    assert data.have_data()
    name = "speech_commands_v0.02"
    (fake / name / "yes/a_nohash_0.wav").unlink()
    with pytest.raises(RuntimeError, match="missing or truncated"):
        data.fetch(download=False)
    assert not data.have_data()
    assert not data._marker(name).exists()


def _move_archives_aside(fake):
    """Take the fixture's archives out of data/dl and keep their bytes (the download path must not see them)."""
    saved = {}
    for path in list((fake / "dl").glob("*.tar.gz")):
        saved[path.name] = path.read_bytes()
        path.unlink()
    return saved


def test_download_passes_timeout_and_verifies(fake, monkeypatch):
    """With no archive in data/dl, fetch() downloads both, passing the module's socket timeout, and leaves no
    partial file."""
    saved = _move_archives_aside(fake)
    calls = []

    def urlopen(url, *args, **kwargs):
        calls.append((url, args, kwargs))
        return io.BytesIO(saved[url.rsplit("/", 1)[-1]])

    monkeypatch.setattr(data.urllib.request, "urlopen", urlopen)
    data.fetch()
    assert [url.rsplit("/", 1)[-1] for url, _, _ in calls] == [f"{n}.tar.gz" for n in data.ARCHIVES]
    got = [kw.get("timeout", "<missing>") for _, _, kw in calls]
    assert all("timeout" in kw for _, _, kw in calls), got
    assert got == [data.DOWNLOAD_TIMEOUT_S] * len(calls)
    for name, body in saved.items():
        assert (fake / "dl" / name).read_bytes() == body
    assert list((fake / "dl").glob("*.part")) == []
    assert data.have_data()


def test_download_timeout_writes_no_archive(fake, monkeypatch):
    """A timeout while reading the response raises, publishes no .tar.gz, and leaves the dataset unverified."""
    _move_archives_aside(fake)
    seen = []

    class _Stall:
        def read(self, n=-1):
            raise TimeoutError("stalled")

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def urlopen(url, *args, **kwargs):
        seen.append(url.rsplit("/", 1)[-1])
        return _Stall()

    monkeypatch.setattr(data.urllib.request, "urlopen", urlopen)
    with pytest.raises(TimeoutError):
        data.fetch()
    assert seen
    for name in seen:
        assert not (fake / "dl" / name).is_file()
    assert not data.have_data()
