"""원천 형식 변경(schema drift) 감지 — 파서가 읽는 열이 원천에서 사라졌는지 본다.

키 부재와 값 비어 있음을 구분한다. 원천이 열을 보냈는데 값이 빈 것은 정상 None이다. 행이 1개 이상일 때
파서가 읽는 열이 **모든 행에서** 없으면 원천이 열 이름을 바꾸거나 뺀 것으로 보고 `SchemaDriftError`를
낸다. 처음 보는 새 열만으로는 실패하지 않고 메시지에만 싣는다.

열 이름은 docs/validation/t001-gdal-receipt.json(실제 SHP TXT 매핑)과 docs/source-analysis.md 기준이다.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from .exceptions import SchemaDriftError

MAX_UNKNOWN_KEYS = 10

# mapping.route_endpoints / ports_from_features가 읽는 SHP 속성 열.
ROUTE_COLUMNS: dict[str, tuple[str, ...]] = {
    'psnr_rute_l': ('strpnt_nm', 'dstntn_nm', 'prtcl_nm', 'psnr_rute_nm', 'psnr_rute_sctn_nm'),
    'piltg_rute_l': ('oc_spce_obj_krnm',),
}
# client.list_api_layers가 공개 SHP layer를 고르는 필터 열(selectMdMetaRelateList.do JSON 행 키).
# 2026-12-02 실측 16행(tests/data/relate_list_2026-12.json)에서 다섯 키는 값이 null·공백이어도 항상 왔다.
API_LAYER_FILTER_COLUMNS: tuple[str, ...] = ('atrbSpceSe', 'serviceAuthCd', 'opnScopeSe', 'maskingYn', 'dwldPosblYn')
PORT_COLUMNS: dict[str, tuple[str, ...]] = {
    'pssh_p': ('pssh_id', 'pssh_trml_nm', 'area_sclas_cd', 'fcl_raddr', 'pssh_tno', 'invs_yr'),
}


def missing_columns(rows: Sequence[Mapping[str, Any]], expected: Iterable[str]) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """모든 행에서 없는 열과, 기대 밖의 열(최대 몇 개)을 돌려준다. 행이 없으면 판정하지 않는다."""
    if not rows:
        return (), ()
    seen: set[str] = set()
    for row in rows:
        seen.update(str(key) for key in row)
    wanted = tuple(expected)
    missing = tuple(name for name in wanted if name not in seen)
    unknown = tuple(sorted(seen - set(wanted))[:MAX_UNKNOWN_KEYS])
    return missing, unknown


def require_columns(rows: Sequence[Mapping[str, Any]], expected: Iterable[str], *, source: str) -> None:
    """파서가 읽는 열이 모든 행에서 없으면 `SchemaDriftError`."""
    missing, unknown = missing_columns(rows, expected)
    if missing:
        raise SchemaDriftError(
            f'{source} 원천 열이 {len(rows)}개 행 모두에 없습니다: {", ".join(missing)}; '
            f'처음 보는 열(최대 {MAX_UNKNOWN_KEYS}개): {", ".join(unknown) or "-"}',
            source=source, missing_fields=missing, unknown_keys=unknown, row_count=len(rows))
