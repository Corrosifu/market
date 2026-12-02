import json
import subprocess
from types import SimpleNamespace

import pytest

from data.demo.dataset import CatalogData, read_catalog
from data.demo.errors import DatasetError
from data.demo.image_package import ImagePackage
from data.demo.load import exclusive_import, import_documents, load_profile
from data.demo.postgres import read_postgres


def test_rejected_document_fails_import_and_never_publishes_staging():
    calls = []

    def run(args, input=None):
        calls.append((args, input))
        rejected = "mongoimport" in args and args[args.index("--collection") + 1].endswith("_products")
        return subprocess.CompletedProcess(args, 1 if rejected else 0, "",
            "0 document(s) imported successfully. 1 document(s) failed to import." if rejected else "")

    documents = {"sellers": [{"_id": "SELLER_SYN_a"}], "products": [{"_id": "PRD_a"}],
                 "offers": [{"_id": "OFFER_SYN_a"}]}
    with pytest.raises(DatasetError, match=r"products.*1 rejet"):
        import_documents(documents, run=run)
    scripts = [args[-1] for args, _ in calls if "mongosh" in args]
    assert not any("bulkWrite" in script for script in scripts)
    assert any(".drop()" in script for script in scripts)


def test_import_success_checks_actual_counts_and_reconciles_only_demo_prefixes():
    calls = []

    def run(args, input=None):
        calls.append((args, input))
        return subprocess.CompletedProcess(args, 0, '{"sellers":1,"products":1,"offers":1}', "")

    documents = {"sellers": [{"_id": "SELLER_SYN_a"}], "products": [{"_id": "PRD_a"}],
                 "offers": [{"_id": "OFFER_SYN_a"}]}
    assert import_documents(documents, run=run) == {"sellers": 1, "products": 1, "offers": 1}
    imports = [args for args, _ in calls if "mongoimport" in args]
    assert len(imports) == 3
    assert all("--stopOnError" in args and "--bypassDocumentValidation" not in args for args in imports)
    commit = next(args[-1] for args, _ in calls if "mongosh" in args and "bulkWrite" in args[-1])
    assert "validationAction" not in commit
    assert "deleteMany" in commit and '"PRD_"' in commit and "$nin" in commit


def test_catalog_is_rebuilt_before_both_imports_and_all_manifest_counts_are_checked(
    monkeypatch, packet, tmp_path, capsys,
):
    catalog = read_catalog(packet, "demo")
    postgres = read_postgres(packet, catalog)
    expected = catalog.counts() | postgres.counts()
    calls = []
    monkeypatch.setattr("data.demo.load.ROOT", tmp_path)
    monkeypatch.delenv("MARKET_IMAGES_PACKAGE", raising=False)

    def run(args, input=None):
        calls.append(args)
        return subprocess.CompletedProcess(args, 0, '{"sellers":4,"products":3,"offers":3}', "")

    def run_pg(args, input=None):
        calls.append(args)
        return subprocess.CompletedProcess(args, 0, json.dumps(postgres.counts()).encode(), b"")

    result = load_profile(packet, "demo", {"profiles": {"demo": expected}}, run=run, run_postgres=run_pg)
    assert result == expected
    assert "images ignorées : paquet absent" in capsys.readouterr().out
    assert calls[0] == ["docker", "compose", "up", "-d", "--build", "--wait", "catalog"]
    assert calls[-1][4:6] == ["postgres", "psql"]
    assert all("mongo" in args for args in calls[1:-1])
    # Les nouvelles clés du manifeste sont aussi contrôlées avant toute écriture.
    calls.clear()
    with pytest.raises(DatasetError, match="manifeste"):
        load_profile(packet, "demo", {"profiles": {"demo": expected | {"payments": 99}}},
                     run=run, run_postgres=run_pg)
    assert not calls
    monkeypatch.setenv("MARKET_IMAGES_PACKAGE", str(tmp_path / "missing"))
    with pytest.raises(DatasetError, match=r"MARKET_IMAGES_PACKAGE.*missing"):
        load_profile(packet, "demo", {"profiles": {"demo": expected}}, run=run, run_postgres=run_pg)
    assert not calls


def test_manifest_mismatch_fails_before_database_changes(monkeypatch, tmp_path):
    selected = CatalogData({"sellers": [], "products": [], "offers": []}, (), 0)
    monkeypatch.setattr("data.demo.load.read_catalog", lambda *args: selected)
    calls = []
    with pytest.raises(DatasetError, match="manifeste"):
        load_profile(tmp_path, "ci", {"profiles": {"ci": {"products": 1}}}, run=calls.append)
    assert not calls


def test_load_stages_photo_keys_even_when_upload_is_skipped(monkeypatch, tmp_path):
    photo = {"key": "cover", "width": 20, "height": 30}
    products = [{"_id": "PRD_book", "title": "Livre"}, {"_id": "PRD_fee", "title": "PACKING CHARGE"},
                {"_id": "PRD_service", "title": "High Resolution Image"}]
    data = CatalogData({"sellers": [], "products": products, "offers": []}, (), 0)
    photos = ImagePackage({}, {p["_id"]: [photo] for p in products}, b"[]")
    staged = []
    monkeypatch.setattr("data.demo.load.ROOT", tmp_path)
    monkeypatch.setattr("data.demo.load.read_catalog", lambda root, profile: data)
    monkeypatch.setattr("data.demo.load.prepare_images", lambda *_args, **_kwargs: photos)
    monkeypatch.setattr("data.demo.load.upload_images", lambda *_args: (0, 0, 1))

    orders = {"orders": 0, "order_items": 0}
    monkeypatch.setattr("data.demo.load.read_postgres", lambda *_args: SimpleNamespace(counts=lambda: orders))
    monkeypatch.setattr("data.demo.load.import_postgres", lambda *_args, **_kwargs: orders)

    def run(args, input=None):
        if "mongoimport" in args and any(value.endswith("_products") for value in args):
            staged.extend(json.loads(line) for line in input.splitlines())
        return subprocess.CompletedProcess(args, 0, '{"sellers":0,"products":3,"offers":0}', "")

    load_profile(tmp_path, "ci", {"profiles": {"ci": data.counts()}}, run=run)
    assert [row.get("images") for row in staged] == [[photo], None, None]


def test_concurrent_import_is_refused_and_the_lock_recovers_after_error(tmp_path):
    with pytest.raises(RuntimeError):
        with exclusive_import(tmp_path):
            with pytest.raises(DatasetError, match="déjà en cours"):
                with exclusive_import(tmp_path):
                    pytest.fail("Import concurrent admis")
            raise RuntimeError("interruption simulée")
    with exclusive_import(tmp_path):
        pass
