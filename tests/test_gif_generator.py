from __future__ import annotations

from pathlib import Path

import pytest
from PIL import Image

from imessage_hub.config import HubConfig, PathsConfig
from imessage_hub.gif_generator import generate_image_gif, generate_text_gif
from imessage_hub.mcp_server import execute_rpc_action
from imessage_hub.services import HubService


def _make_service(tmp_path: Path) -> HubService:
    cfg = HubConfig(
        paths=PathsConfig(
            data_dir=tmp_path / "data",
            vault_dir=tmp_path / "vault",
            outbox_dir=tmp_path / "outbox",
            chat_db_path=tmp_path / "missing-chat.db",
        )
    )
    return HubService(cfg)


def test_generate_text_gif_vietnamese_and_animated(tmp_path: Path) -> None:
    res = generate_text_gif(
        "Chúc mừng năm mới!",
        tmp_path / "gifs",
        subtitle="Happy New Year",
        style="confetti",
        theme="pink",
        fps=10,
        num_frames=10,
    )
    out = Path(res["path"])
    assert out.exists()
    assert out.read_bytes()[:6] in {b"GIF87a", b"GIF89a"}
    assert res["mode"] == "text"
    assert res["frames"] == 10
    with Image.open(out) as im:
        assert getattr(im, "is_animated", False) is True
        assert getattr(im, "n_frames", 1) == 10


def test_generate_text_gif_rejects_empty_text(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="non-empty"):
        generate_text_gif("   ", tmp_path / "gifs")


def test_generate_image_gif_animates_image_with_caption(tmp_path: Path) -> None:
    src = tmp_path / "donut.png"
    Image.new("RGB", (300, 300), color=(255, 183, 197)).save(src)

    res = generate_image_gif(
        str(src),
        tmp_path / "gifs",
        text="Dancing Donut!",
        motion="party",
        fps=10,
        num_frames=10,
    )
    out = Path(res["path"])
    assert out.exists()
    assert out.read_bytes()[:6] in {b"GIF87a", b"GIF89a"}
    assert res["mode"] == "image"
    with Image.open(out) as im:
        assert getattr(im, "n_frames", 1) == 10


def test_service_and_rpc_gif_generate_queues_draft_without_autosend(tmp_path: Path) -> None:
    svc = _make_service(tmp_path)
    standalone = execute_rpc_action(
        svc,
        "gif_generate",
        {"text": "Hello world", "style": "sparkle", "theme": "neon"},
    )
    assert standalone["ok"] is True
    assert standalone["sent"] is False
    assert Path(standalone["gif"]["path"]).exists()

    # With a contact and owner_commanded=False, must queue a draft (never auto-send)
    svc.resolve_owner_send_target = lambda _contact: {  # type: ignore[method-assign]
        "certain": True,
        "handle": "+15550101234",
        "name": "Jordan Taylor",
        "chat_id": None,
    }
    queued = svc.generate_gif(
        text="On my way!",
        style="bounce",
        theme="mint",
        contact="Jordan Taylor",
        caption="Coming!",
        owner_commanded=False,
    )
    assert queued["ok"] is True
    assert queued["sent"] is False
    assert queued["approval_required"] is True
    assert queued["draft"]["status"] == "pending"
    assert queued["draft"]["attachment_mime"] == "image/gif"


def test_send_gif_falls_back_to_generate_when_library_empty(tmp_path: Path) -> None:
    svc = _make_service(tmp_path)
    svc.search_gifs = lambda query, limit=6: {"ok": True, "results": []}  # type: ignore[method-assign]
    svc.resolve_owner_send_target = lambda _contact: {  # type: ignore[method-assign]
        "certain": True,
        "handle": "+15550101234",
        "name": "Jordan Taylor",
        "chat_id": None,
    }
    res = svc.send_gif(
        contact="Jordan Taylor",
        query="super rare niche celebration",
        owner_commanded=False,
    )
    assert res["ok"] is True
    assert res["fallback_generated"] is True
    assert res["sent"] is False
    assert res["approval_required"] is True
    assert Path(res["gif"]["path"]).exists()
