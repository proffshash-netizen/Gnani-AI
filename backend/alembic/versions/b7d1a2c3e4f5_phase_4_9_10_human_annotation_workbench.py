"""phase_4_9_10_human_annotation_workbench

Revision ID: b7d1a2c3e4f5
Revises: 919e1f438057
Create Date: 2026-11-26 08:35:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from app.models.recording import MySQLUUID

# revision identifiers, used by Alembic.
revision: str = 'b7d1a2c3e4f5'
down_revision: Union[str, None] = '919e1f438057'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 1. Create annotation_sets table
    op.create_table(
        'annotation_sets',
        sa.Column('id', MySQLUUID(), nullable=False),
        sa.Column('recording_id', MySQLUUID(), nullable=False),
        sa.Column('transcription_id', MySQLUUID(), nullable=True),
        sa.Column('annotator_id', sa.String(length=100), nullable=False),
        sa.Column('version', sa.String(length=50), nullable=False, server_default='1.0.0'),
        sa.Column(
            'status',
            sa.Enum('draft', 'submitted', 'under_review', 'approved', 'rejected', 'revision_required', name='annotation_set_status'),
            nullable=False,
            server_default='draft',
        ),
        sa.Column('audio_sha256', sa.String(length=64), nullable=False),
        sa.Column('reviewer_id', sa.String(length=100), nullable=True),
        sa.Column('reviewer_notes', sa.Text(), nullable=True),
        sa.Column('methodology_notes', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(['recording_id'], ['recordings.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['transcription_id'], ['transcriptions.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_annotation_sets_recording_id'), 'annotation_sets', ['recording_id'], unique=False)
    op.create_index(op.f('ix_annotation_sets_annotator_id'), 'annotation_sets', ['annotator_id'], unique=False)
    op.create_index(op.f('ix_annotation_sets_status'), 'annotation_sets', ['status'], unique=False)

    # 2. Create word_annotations table
    op.create_table(
        'word_annotations',
        sa.Column('id', MySQLUUID(), nullable=False),
        sa.Column('annotation_set_id', MySQLUUID(), nullable=False),
        sa.Column('token_index', sa.Integer(), nullable=False),
        sa.Column('word', sa.String(length=255), nullable=False),
        sa.Column('start_time_seconds', sa.Float(), nullable=True),
        sa.Column('end_time_seconds', sa.Float(), nullable=True),
        sa.Column(
            'script_category',
            sa.Enum('english_latin', 'tamil_romanized', 'tamil_unicode', 'numeric', 'mixed_or_other', 'unintelligible', name='token_script_category'),
            nullable=False,
            server_default='mixed_or_other',
        ),
        sa.Column(
            'certainty',
            sa.Enum('verified', 'uncertain', 'unintelligible', 'not_annotated', name='annotation_certainty'),
            nullable=False,
            server_default='not_annotated',
        ),
        sa.Column('is_overlapping', sa.Boolean(), nullable=False, server_default=sa.text('0')),
        sa.Column('speaker_label', sa.String(length=50), nullable=True),
        sa.Column('notes', sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(['annotation_set_id'], ['annotation_sets.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_word_annotations_annotation_set_id'), 'word_annotations', ['annotation_set_id'], unique=False)
    op.create_index(op.f('ix_word_annotations_token_index'), 'word_annotations', ['token_index'], unique=False)


def downgrade() -> None:
    op.drop_index(op.f('ix_word_annotations_token_index'), table_name='word_annotations')
    op.drop_index(op.f('ix_word_annotations_annotation_set_id'), table_name='word_annotations')
    op.drop_table('word_annotations')

    op.drop_index(op.f('ix_annotation_sets_status'), table_name='annotation_sets')
    op.drop_index(op.f('ix_annotation_sets_annotator_id'), table_name='annotation_sets')
    op.drop_index(op.f('ix_annotation_sets_recording_id'), table_name='annotation_sets')
    op.drop_table('annotation_sets')
