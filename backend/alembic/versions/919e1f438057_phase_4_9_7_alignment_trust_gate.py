"""phase_4_9_7_alignment_trust_gate

Revision ID: 919e1f438057
Revises: 952e453a8913
Create Date: 2026-11-20 10:12:50.005540

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '919e1f438057'
down_revision: Union[str, None] = '952e453a8913'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column('alignment_runs', sa.Column('transcript_provenance', sa.Enum('gnani_prisma_same_recording', 'manually_authored', 'user_supplied_external', 'imported_transcript', 'synthetic_test_data', 'unknown', name='transcript_provenance'), server_default='unknown', nullable=False))
    op.add_column('alignment_runs', sa.Column('correspondence', sa.Enum('verified_source_association', 'unverified_correspondence', 'contradictory_provenance', 'not_assessed', 'insufficient_evidence', name='transcript_audio_correspondence'), server_default='not_assessed', nullable=False))
    op.add_column('alignment_runs', sa.Column('classification', sa.Enum('trust_eligible_alignment', 'diagnostic_alignment', 'rejected_alignment', name='alignment_classification'), server_default='diagnostic_alignment', nullable=False))
    op.add_column('alignment_runs', sa.Column('word_boundary_accuracy_assessed', sa.Boolean(), server_default=sa.text('0'), nullable=False))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('alignment_runs', 'word_boundary_accuracy_assessed')
    op.drop_column('alignment_runs', 'classification')
    op.drop_column('alignment_runs', 'correspondence')
    op.drop_column('alignment_runs', 'transcript_provenance')
