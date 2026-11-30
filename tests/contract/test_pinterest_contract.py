from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, ClassVar

import pytest

from dk_publishing.adapters.platforms.pinterest import MAX_TITLE, build_pinterest
from dk_publishing.application.ports import Publisher
from dk_publishing.domain.publishing import Rendition, VariantSnapshot
from tests.contract.publisher_contract import PublisherContract, SnapshotFactory
from tests.support import CAPS, T0
from tests.support.fake_telegram import FakeNotifier
from tests.support.fake_tiktok import MemoryLog


class TestPinterest(PublisherContract):
    bad_content: ClassVar[Mapping[str, Any]] = {
        "title": "x" * (MAX_TITLE + 1)
    }  # over the title limit

    @pytest.fixture
    def publisher(self) -> Publisher:
        return build_pinterest(CAPS, FakeNotifier(), MemoryLog())

    @pytest.fixture
    def media(self, tmp_path: Path) -> Sequence[Rendition]:
        path = tmp_path / "pic.jpg"
        path.write_bytes(b"IMAGEBYTES")
        return [Rendition("original", str(path), "sha")]

    @pytest.fixture
    def snapshot(self) -> SnapshotFactory:
        variant_id = str(uuid.uuid4())

        def make(content: Mapping[str, Any]) -> VariantSnapshot:
            merged = {
                "title": "Kacchi biryani in Berlin",
                "board": "Kacchi Biryani Berlin",
                "caption": "Slow-cooked kacchi",
                "media": [{"name": "pic.jpg", "drive_file_id": "F", "md5": "m"}],
                **content,
            }
            return VariantSnapshot(variant_id, "dk", "pinterest", "acct", T0, merged)

        return make
