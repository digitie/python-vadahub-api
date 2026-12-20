"""적대적 리뷰 수정 사항(ZIP 헤더 스푸핑, 하드링크 대체, 비유한 float·bool 상태 거부)을 검증한다."""

from __future__ import annotations

import errno
import math
import os
from pathlib import Path
import struct
from types import SimpleNamespace
from unittest.mock import AsyncMock
import zipfile

import pytest

from vadahub import ArchiveError, ArchiveLimits, Dataset, LibraryResource, SchemaError, VadaHubClient
from vadahub._archive import inspect_archive, publish_exclusive


def _make_spoofed_zip(path: Path, payload: bytes, spoofed_size: int = 1) -> None:
    """실제 압축 해제 크기는 크지만 ZIP 헤더의 uncompressed size를 작게 위조한 아카이브를 만든다."""
    with zipfile.ZipFile(path, 'w', compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr('bomb.txt', payload)
    raw = bytearray(path.read_bytes())
    # Local file header (PK\x03\x04): uncompressed size is at offset 22..26
    lfh = raw.index(b'PK\x03\x04')
    raw[lfh + 22:lfh + 26] = struct.pack('<I', spoofed_size)
    # Central directory header (PK\x01\x02): uncompressed size is at offset 24..28
    cdh = raw.index(b'PK\x01\x02')
    raw[cdh + 24:cdh + 28] = struct.pack('<I', spoofed_size)
    path.write_bytes(bytes(raw))


def test_inspect_archive_blocks_spoofed_header_expansion(tmp_path: Path) -> None:
    archive = tmp_path / 'spoofed.zip'
    # 압축 크기가 4096바이트를 넘도록 앞부분에 비압축성 패턴을 넣어 CRC EOF 검사 전에 실제 해제 크기 제한을 검증한다.
    payload = os.urandom(8192) + b'A' * 65536
    _make_spoofed_zip(archive, payload, spoofed_size=1)
    limits = ArchiveLimits(archive_bytes=1024 * 1024, members=4, member_bytes=4096, expanded_bytes=8192, ratio=1000)
    with pytest.raises(ArchiveError):
        inspect_archive(archive, limits)


def test_publish_exclusive_falls_back_when_hardlink_unsupported(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    src = tmp_path / 'staged.part'
    dst = tmp_path / 'final.zip'
    src.write_bytes(b'payload')

    def fake_link(_src: Path, _dst: Path) -> None:
        raise OSError(errno.ENOTSUP, 'Operation not supported')

    monkeypatch.setattr('vadahub._archive.os.link', fake_link)
    publish_exclusive(src, dst)
    assert dst.read_bytes() == b'payload'
    assert not src.exists()


def test_publish_exclusive_preserves_no_clobber_on_fallback(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    src = tmp_path / 'staged.part'
    dst = tmp_path / 'final.zip'
    src.write_bytes(b'new')
    dst.write_bytes(b'existing')

    def fake_link(_src: Path, _dst: Path) -> None:
        raise OSError(errno.EPERM, 'Operation not permitted')

    monkeypatch.setattr('vadahub._archive.os.link', fake_link)
    with pytest.raises(FileExistsError):
        publish_exclusive(src, dst)
    assert dst.read_bytes() == b'existing'


async def test_post_rejects_bool_status_and_non_finite_json(browser) -> None:
    browser.page.evaluate = AsyncMock(return_value={'status': True, 'text': '{}'})
    async with VadaHubClient() as client:
        with pytest.raises(SchemaError, match='웹 전송 응답 계약'):
            await client._post(browser.page, '/test.do', {})

        browser.page.evaluate = AsyncMock(return_value={'status': 200, 'text': '{"v": NaN}'})
        with pytest.raises(SchemaError, match='잘못된 JSON 응답'):
            await client._post(browser.page, '/test.do', {})


async def test_table_preview_rejects_non_finite_float(browser, monkeypatch: pytest.MonkeyPatch) -> None:
    dataset = Dataset('documents', '1', '20260101', '문서', 'https://vadahub.go.kr/renew/data/index.do')
    resource = LibraryResource(
        dataset=dataset,
        resource_id='10',
        title='샘플',
        source_name='sample',
        format='TABLE',
        attribute_kind='ATTRIBUTE',
        service_auth='OPEN',
        open_scope='ALL',
        grid_available=True,
        download_available=False,
        masked=False,
    )
    async with VadaHubClient() as client:
        monkeypatch.setattr(client, '_current_resource', AsyncMock(return_value=resource))
        monkeypatch.setattr(
            client,
            '_post',
            AsyncMock(return_value={
                'resultOriginalOrder': ['col1'],
                'resultOrder': ['컬럼1'],
                'jsonArr': [{'col1': math.nan}],
            }),
        )
        with pytest.raises(SchemaError, match='공개 테이블 미리보기 schema 불일치'):
            await client.get_table_preview(resource)
