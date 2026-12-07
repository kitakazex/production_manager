"""Standalone EBOM template/snippet prototype logic. No production DB access."""
from __future__ import annotations
from collections import OrderedDict
from datetime import datetime, timezone
from typing import Any


def expand_ebom(catalog: dict[str, Any], model_id: str, production_no: str,
                assembly_process: str, selected_options: list[str]) -> dict[str, Any]:
    if not production_no.strip():
        raise ValueError('製番を入力してください')
    if not assembly_process.strip():
        raise ValueError('組立工程を入力してください')
    models = catalog.get('models', {})
    kits = catalog.get('kits', {})
    if model_id not in models:
        raise ValueError('機種テンプレートが見つかりません')
    model = models[model_id]
    available = model['optional_kits']
    if len(selected_options) != len(set(selected_options)) or any(k not in available for k in selected_options):
        raise ValueError('選択したオプションが重複または対象外です')
    selected_kit_ids = list(model['base_kits']) + [k for k in available if k in selected_options]
    # Prevent one kit being expanded twice even if catalog contains an accidental overlap.
    if len(selected_kit_ids) != len(set(selected_kit_ids)):
        raise ValueError('同じキットを重複展開できません')
    merged: OrderedDict[str, dict[str, Any]] = OrderedDict()
    for kit_id in selected_kit_ids:
        kit = kits.get(kit_id)
        if not kit:
            raise ValueError(f'キットがありません: {kit_id}')
        for part in kit['parts']:
            part_no = str(part['part_no']).strip()
            qty = part['quantity']
            if not part_no or type(qty) is not int or qty <= 0:
                raise ValueError(f'{kit_id}: 品番または数量が不正です')
            attrs = {k: str(part.get(k, '')) for k in ('part_name', 'drawing_no', 'material')}
            if part_no not in merged:
                merged[part_no] = {'part_no': part_no, **attrs, 'quantity': 0, 'sources': []}
            elif any(merged[part_no][k] != v for k, v in attrs.items()):
                raise ValueError(f'{part_no}: キット間で品名・図番・材質が一致しません')
            merged[part_no]['quantity'] += qty
            merged[part_no]['sources'].append({'kit_id': kit_id, 'quantity': qty})
    return {
        'schema_version': 1,
        'production_no': production_no.strip(),
        'assembly_process': assembly_process.strip(),
        'model_id': model_id,
        'model_name': model['name'],
        'template_version': model['version'],
        'selected_kits': [{'kit_id': kid, 'kit_name': kits[kid]['name'], 'version': kits[kid]['version']}
                          for kid in selected_kit_ids],
        'parts': list(merged.values()),
        'generated_at': datetime.now(timezone.utc).isoformat(timespec='seconds'),
    }


def bom_csv_rows(snapshot: dict[str, Any]) -> list[list[str | int]]:
    rows = [['製番', '組立工程', '品番', '品名', '数量', '図番', '材質', '備考']]
    for part in snapshot['parts']:
        rows.append([snapshot['production_no'], snapshot['assembly_process'],
                     part['part_no'], part['part_name'], part['quantity'],
                     part['drawing_no'], part['material'], 'EBOM試作出力・検証用'])
    return rows
