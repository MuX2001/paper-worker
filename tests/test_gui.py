import time
import tkinter as tk
from unittest.mock import patch

import pytest

from paper_worker.gui import PaperWorkerApp, create_root
from paper_worker.zotero_sync import BIBLIOGRAPHY_ONLY


def test_gui_background_and_settings(tmp_path):
    try:
        root = create_root()
    except tk.TclError as exc:
        pytest.skip(f"Tk display unavailable: {exc}")
    root.withdraw()
    app = PaperWorkerApp(root, tmp_path / "config.yaml")
    try:
        assert str(app.poll_button.cget("state")) == "disabled"
        app.fields["obsidian_vault_dir"].set(str(tmp_path / "notes"))
        app.save()
        assert (tmp_path / "config.yaml").exists()
        from types import SimpleNamespace

        app.drop(SimpleNamespace(data="{D:/my folder/paper.pdf}"))
        assert app.paper_input.get() == "D:/my folder/paper.pdf"
        app.paper_input.set("1706.03762")
        app.start(False)
        assert not app.busy and "目标分类" in app.status.get()
        app.collections = {"Robotics / Motion": "LBRY1234"}
        app.collection.set("Robotics / Motion")
        app.refresh_quota = lambda: None

        def fake_run(*args, **kwargs):
            kwargs["log"]("Background progress")

        with patch("paper_worker.gui.run_pipeline", side_effect=fake_run) as runner:
            app.start(False)
            assert app.busy
            deadline = time.monotonic() + 3
            while app.busy and time.monotonic() < deadline:
                root.update()
                time.sleep(0.02)
            runner.assert_called_once()
        assert not app.busy
        assert app.status.get() == "入库完成"
        assert runner.call_args.args[1].zotero.collection_key == "LBRY1234"
        app.toggle_log()
        assert app.log_widget.frame.winfo_manager() == "grid"
        app.toggle_log()
        assert not app.log_widget.frame.winfo_manager()
        assert "Background progress" in app.log_widget.get("1.0", "end")
        assert str(app.log_widget["state"]) == "disabled"
        for sync_only in (False, True):
            target = "sync_zotero" if sync_only else "run_pipeline"
            partial = SimpleNamespace(state="partial", attachment_key=None)
            with patch(f"paper_worker.gui.{target}", return_value=partial):
                app.start(False, sync_only=sync_only)
                deadline = time.monotonic() + 3
                while app.busy and time.monotonic() < deadline:
                    root.update()
                    time.sleep(0.02)
                assert app.status.get() == BIBLIOGRAPHY_ONLY
    finally:
        app.close()
