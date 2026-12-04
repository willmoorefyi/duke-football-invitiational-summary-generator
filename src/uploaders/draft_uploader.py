"""
Draft uploader: stores one item per season under ``PK = DRAFT#{league_id}``,
``SK = SEASON#{year}`` in the shared fantasy-league-data table.

An item holds ~216 picks + ~240 roster entries (~60-80 KB), well under DynamoDB's
400 KB item limit.
"""

import logging
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Dict, List, Optional

from src.models.draft_models import SeasonDraft

logger = logging.getLogger(__name__)


def _to_dynamo(obj: Any) -> Any:
    if isinstance(obj, float):
        return int(obj) if obj == int(obj) else Decimal(str(obj))
    if isinstance(obj, dict):
        return {k: _to_dynamo(v) for k, v in obj.items() if v is not None}
    if isinstance(obj, list):
        return [_to_dynamo(v) for v in obj]
    return obj


def _from_dynamo(obj: Any) -> Any:
    if isinstance(obj, Decimal):
        return int(obj) if obj == obj.to_integral_value() else float(obj)
    if isinstance(obj, dict):
        return {k: _from_dynamo(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_from_dynamo(v) for v in obj]
    return obj


class DraftUploader:
    """Upload/fetch draft seasons in DynamoDB."""

    def __init__(self, dynamodb_resource=None, table_name: str = "fantasy-league-data"):
        if dynamodb_resource is None:
            import boto3
            dynamodb_resource = boto3.resource('dynamodb')
        self.table = dynamodb_resource.Table(table_name)

    @staticmethod
    def partition_key(league_id) -> str:
        return f"DRAFT#{league_id}"

    def build_item(self, season: SeasonDraft) -> Dict[str, Any]:
        data = season.model_dump(mode='json')
        item = {
            'season_week': self.partition_key(season.league_id),
            'data_type_id': f"SEASON#{season.year}",
            'uploaded_at': datetime.now(timezone.utc).isoformat(),
        }
        item.update(data)
        return _to_dynamo(item)

    def upload_season(self, season: SeasonDraft, dry_run: bool = False) -> Dict[str, Any]:
        item = self.build_item(season)
        if not dry_run:
            self.table.put_item(Item=item)
        logger.info(f"{'[dry-run] ' if dry_run else ''}Stored {item['data_type_id']} "
                    f"({len(season.picks)} picks, {len(season.final_rosters)} rostered)")
        return {'pk': item['season_week'], 'sk': item['data_type_id'], 'dry_run': dry_run}

    def fetch_all_seasons(self, league_id) -> Dict[int, Dict[str, Any]]:
        """All stored seasons, keyed by year (plain ints/floats, no Decimals)."""
        items: List[Dict[str, Any]] = []
        kwargs = dict(KeyConditionExpression='season_week = :pk',
                      ExpressionAttributeValues={':pk': self.partition_key(league_id)})
        while True:
            resp = self.table.query(**kwargs)
            items.extend(resp.get('Items', []))
            if 'LastEvaluatedKey' not in resp:
                break
            kwargs['ExclusiveStartKey'] = resp['LastEvaluatedKey']
        out: Dict[int, Dict[str, Any]] = {}
        for it in items:
            if str(it.get('data_type_id', '')).startswith('SEASON#'):
                season = _from_dynamo(it)
                out[int(season['year'])] = season
        return out

    def fetch_season(self, league_id, year: int) -> Optional[Dict[str, Any]]:
        resp = self.table.get_item(Key={'season_week': self.partition_key(league_id),
                                        'data_type_id': f"SEASON#{year}"})
        item = resp.get('Item')
        return _from_dynamo(item) if item else None
