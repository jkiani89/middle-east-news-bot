"""Unit tests for Alembic configuration and migrations."""

from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory


def test_alembic_config_and_script_directory():
    ini_path = Path(__file__).resolve().parents[1] / "alembic.ini"
    assert ini_path.exists()

    cfg = Config(str(ini_path))
    script = ScriptDirectory.from_config(cfg)

    # Verify revisions exist in script directory
    revisions = list(script.walk_revisions())
    rev_ids = [r.revision for r in revisions]

    # Snapshot: verify known migrations exist (update this list when adding migrations)
    assert len(revisions) >= 4
    assert "b7d910315d55" in rev_ids  # initial schema
    assert "ec4cd113bf5a" in rev_ids  # text_source
    assert "e24bf6e4d3eb" in rev_ids  # parent_event_id
    assert "f1a2b3c4d5e6" in rev_ids  # gemini_rotator_tables
    assert "a7d3c1e9f2b4" in rev_ids  # article attempt tracking
    assert "a7c1d2e3f4b5" in rev_ids  # bulletin_slots
    assert "c3d4e5f6a7b8" in rev_ids  # telegraph_reports
    assert "9a8b7c6d5e4f" in rev_ids  # article has_media
    assert "8b7c6d5e4f3a" in rev_ids  # gemini_usage
    assert "a8b9c0d1e2f3" in rev_ids  # summaries event_id index
    assert "b1c2d3e4f5a6" in rev_ids  # article processing claim lease/fence fields
    assert "d2e3f4a5b6c7" in rev_ids  # publication operation ledger
    assert "df1732d3cc85" in rev_ids  # publication operations constraint reconciliation

    # Structural: no branch conflicts (single linear chain)
    heads = script.get_heads()
    assert len(heads) == 1, f"Multiple heads detected: {heads}"

    # Snapshot: current head (update when intentionally adding migrations)
    head_rev = script.get_current_head()
    assert head_rev == "df1732d3cc85"

    # Structural: new revision follows d2e3f4a5b6c7
    new_rev = script.get_revision("df1732d3cc85")
    assert new_rev is not None
    assert new_rev.down_revision == "d2e3f4a5b6c7"
