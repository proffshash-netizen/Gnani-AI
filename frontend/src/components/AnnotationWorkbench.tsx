import { useState, useEffect } from 'react';
import {
  listAnnotationSets,
  createAnnotationSet,
  updateAnnotationSet,
  submitAnnotationSet,
  reviewAnnotationSet,
  getInterAnnotatorComparison,
  fetchRecordingAudioBlobUrl,
} from '../api/recordings';
import type {
  AnnotationSetRead,
  InterAnnotatorComparisonReport,
  TokenScriptCategory,
  AnnotationCertainty,
  WordAnnotationCreate,
} from '../api/recordings';

interface AnnotationWorkbenchProps {
  recordingId: string;
  transcriptText?: string | null;
}

export function AnnotationWorkbench({ recordingId, transcriptText }: AnnotationWorkbenchProps) {
  const [annotationSets, setAnnotationSets] = useState<AnnotationSetRead[]>([]);
  const [activeSet, setActiveSet] = useState<AnnotationSetRead | null>(null);
  const [annotatorId, setAnnotatorId] = useState<string>('annotator_1');
  const [reviewerId, setReviewerId] = useState<string>('lead_reviewer');
  const [loading, setLoading] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);
  const [successMsg, setSuccessMsg] = useState<string | null>(null);
  const [comparisonReport, setComparisonReport] = useState<InterAnnotatorComparisonReport | null>(null);

  // Editable token draft state
  const [tokens, setTokens] = useState<WordAnnotationCreate[]>([]);
  const [methodologyNotes, setMethodologyNotes] = useState<string>('');
  const [audioUrl, setAudioUrl] = useState<string | undefined>(undefined);

  useEffect(() => {
    let active = true;
    let objectUrl: string | undefined;
    fetchRecordingAudioBlobUrl(recordingId)
      .then((url) => {
        if (active) {
          objectUrl = url;
          setAudioUrl(url);
        } else {
          URL.revokeObjectURL(url);
        }
      })
      .catch(() => {
        if (active) setAudioUrl(undefined);
      });
    return () => {
      active = false;
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [recordingId]);

  useEffect(() => {
    loadSets();
  }, [recordingId]);

  async function loadSets() {
    setLoading(true);
    setError(null);
    try {
      const sets = await listAnnotationSets(recordingId);
      setAnnotationSets(sets);
      if (sets.length > 0) {
        selectSet(sets[0]);
      } else if (transcriptText) {
        initializeTokensFromTranscript(transcriptText);
      }
      // Load comparison if at least 2 sets
      if (sets.length >= 2) {
        const cmp = await getInterAnnotatorComparison(recordingId);
        setComparisonReport(cmp);
      } else {
        setComparisonReport(null);
      }
    } catch (err: any) {
      setError(err?.response?.data?.detail || 'Failed to load annotation sets.');
    } finally {
      setLoading(false);
    }
  }

  function initializeTokensFromTranscript(text: string) {
    const rawTokens = text.trim().split(/\s+/);
    const initial: WordAnnotationCreate[] = rawTokens.map((w, idx) => ({
      token_index: idx,
      word: w,
      start_time_seconds: null,
      end_time_seconds: null,
      certainty: 'not_annotated',
      script_category: /^[\u0B80-\u0BFF]+$/.test(w) ? 'tamil_unicode' : 'english_latin',
      is_overlapping: false,
    }));
    setTokens(initial);
    setActiveSet(null);
  }

  function selectSet(set: AnnotationSetRead) {
    setActiveSet(set);
    setAnnotatorId(set.annotator_id);
    setMethodologyNotes(set.methodology_notes || '');
    setTokens(
      set.word_annotations.map((w) => ({
        token_index: w.token_index,
        word: w.word,
        start_time_seconds: w.start_time_seconds,
        end_time_seconds: w.end_time_seconds,
        script_category: w.script_category,
        certainty: w.certainty,
        is_overlapping: w.is_overlapping,
        speaker_label: w.speaker_label,
        notes: w.notes,
      }))
    );
  }

  function updateTokenField(idx: number, field: keyof WordAnnotationCreate, value: any) {
    setTokens((prev) => {
      const copy = [...prev];
      copy[idx] = { ...copy[idx], [field]: value };
      return copy;
    });
  }

  async function handleSaveDraft() {
    setLoading(true);
    setError(null);
    setSuccessMsg(null);
    try {
      if (activeSet) {
        const updated = await updateAnnotationSet(
          recordingId,
          activeSet.id,
          { methodology_notes: methodologyNotes, word_annotations: tokens },
          annotatorId
        );
        setActiveSet(updated);
        setSuccessMsg(`Draft updated successfully (v${updated.version}).`);
      } else {
        const created = await createAnnotationSet(recordingId, {
          annotator_id: annotatorId,
          methodology_notes: methodologyNotes,
          word_annotations: tokens,
        });
        setActiveSet(created);
        setSuccessMsg(`Created new draft annotation set for '${annotatorId}'.`);
      }
      await loadSets();
    } catch (err: any) {
      setError(err?.response?.data?.detail || 'Failed to save draft.');
    } finally {
      setLoading(false);
    }
  }

  async function handleSubmit() {
    if (!activeSet) return;
    setLoading(true);
    setError(null);
    try {
      const submitted = await submitAnnotationSet(recordingId, activeSet.id, annotatorId);
      setActiveSet(submitted);
      setSuccessMsg(`Annotation set submitted for review! Status: ${submitted.status}`);
      await loadSets();
    } catch (err: any) {
      setError(err?.response?.data?.detail || 'Failed to submit annotation set.');
    } finally {
      setLoading(false);
    }
  }

  async function handleReview(action: 'approved' | 'rejected' | 'revision_required') {
    if (!activeSet) return;
    setLoading(true);
    setError(null);
    try {
      const reviewed = await reviewAnnotationSet(recordingId, activeSet.id, {
        reviewer_id: reviewerId,
        action,
        reviewer_notes: `Formally ${action} by lead reviewer.`,
      });
      setActiveSet(reviewed);
      setSuccessMsg(`Annotation set reviewed: ${reviewed.status.toUpperCase()}`);
      await loadSets();
    } catch (err: any) {
      setError(err?.response?.data?.detail || 'Failed to review annotation set.');
    } finally {
      setLoading(false);
    }
  }

  const isEditable = !activeSet || activeSet.status === 'draft' || activeSet.status === 'revision_required';

  return (
    <div style={{ marginTop: '2rem', padding: '1.5rem', background: '#f8fafc', borderRadius: '8px', border: '1px solid #e2e8f0' }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '1rem' }}>
        <h3 style={{ margin: 0, fontSize: '1.25rem', color: '#0f172a' }}>
          🎧 Human Ground-Truth Annotation Workbench (Phase 4.9.10)
        </h3>
        <span style={{ fontSize: '0.85rem', color: '#64748b' }}>
          Strict Isolation &amp; Inter-Annotator Agreement Engine
        </span>
      </div>

      <div style={{ marginBottom: '1rem', padding: '0.75rem', background: '#eff6ff', borderRadius: '6px', border: '1px solid #bfdbfe' }}>
        <p style={{ margin: 0, fontSize: '0.85rem', color: '#1e40af' }}>
          <strong>Reliability Guardrail:</strong> Human reference boundaries must be manually assigned by listening to genuine audio.
          Model predictions are never auto-filled as human ground truth. Inter-annotator agreement measures human observer consensus, not model accuracy.
        </p>
      </div>

      {/* Audio Playback Controls */}
      <div style={{ marginBottom: '1.5rem', padding: '1rem', background: '#ffffff', borderRadius: '6px', border: '1px solid #cbd5e1' }}>
        <label style={{ display: 'block', fontWeight: 600, fontSize: '0.9rem', marginBottom: '0.5rem', color: '#334155' }}>
          Authenticated Audio Playback (Range Seeking &amp; Speed Controls):
        </label>
        <audio
          controls
          src={audioUrl}
          style={{ width: '100%', outline: 'none' }}
        >
          Your browser does not support audio playback.
        </audio>
      </div>

      {/* Annotator Set Selection & Isolation Control */}
      <div style={{ display: 'flex', gap: '1rem', flexWrap: 'wrap', marginBottom: '1rem' }}>
        <div style={{ flex: '1 1 200px' }}>
          <label style={{ display: 'block', fontSize: '0.85rem', fontWeight: 600, color: '#475569' }}>
            Current Annotator ID:
          </label>
          <input
            type="text"
            value={annotatorId}
            onChange={(e) => setAnnotatorId(e.target.value)}
            disabled={!isEditable}
            style={{ width: '100%', padding: '0.4rem', borderRadius: '4px', border: '1px solid #cbd5e1', fontSize: '0.9rem' }}
          />
        </div>

        <div style={{ flex: '2 1 300px' }}>
          <label style={{ display: 'block', fontSize: '0.85rem', fontWeight: 600, color: '#475569' }}>
            Select Annotation Set:
          </label>
          <select
            value={activeSet?.id || 'new'}
            onChange={(e) => {
              if (e.target.value === 'new') {
                if (transcriptText) initializeTokensFromTranscript(transcriptText);
              } else {
                const s = annotationSets.find((x) => x.id === e.target.value);
                if (s) selectSet(s);
              }
            }}
            style={{ width: '100%', padding: '0.4rem', borderRadius: '4px', border: '1px solid #cbd5e1', fontSize: '0.9rem' }}
          >
            <option value="new">+ Create New Draft Set</option>
            {annotationSets.map((s) => (
              <option key={s.id} value={s.id}>
                {s.annotator_id} — {s.status.toUpperCase()} (v{s.version}) [{s.word_annotations.length} tokens]
              </option>
            ))}
          </select>
        </div>

        {activeSet && (
          <div style={{ alignSelf: 'flex-end', padding: '0.4rem 0.8rem', borderRadius: '4px', background: '#f1f5f9', fontWeight: 600, fontSize: '0.85rem' }}>
            Status: <span style={{ color: activeSet.status === 'approved' ? '#16a34a' : '#2563eb' }}>{activeSet.status.toUpperCase()}</span>
          </div>
        )}
      </div>

      {error && (
        <div style={{ padding: '0.75rem', background: '#fef2f2', border: '1px solid #fecaca', borderRadius: '4px', color: '#991b1b', marginBottom: '1rem', fontSize: '0.85rem' }}>
          {error}
        </div>
      )}
      {successMsg && (
        <div style={{ padding: '0.75rem', background: '#f0fdf4', border: '1px solid #bbf7d0', borderRadius: '4px', color: '#166534', marginBottom: '1rem', fontSize: '0.85rem' }}>
          {successMsg}
        </div>
      )}

      {/* Token Annotation Table */}
      <div style={{ overflowX: 'auto', marginBottom: '1.5rem', background: '#ffffff', borderRadius: '6px', border: '1px solid #cbd5e1' }}>
        <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: '0.85rem' }}>
          <thead>
            <tr style={{ background: '#f1f5f9', borderBottom: '1px solid #cbd5e1', textAlign: 'left' }}>
              <th style={{ padding: '0.5rem' }}>#</th>
              <th style={{ padding: '0.5rem' }}>Word</th>
              <th style={{ padding: '0.5rem' }}>Start (s)</th>
              <th style={{ padding: '0.5rem' }}>End (s)</th>
              <th style={{ padding: '0.5rem' }}>Script Category</th>
              <th style={{ padding: '0.5rem' }}>Certainty</th>
              <th style={{ padding: '0.5rem' }}>Overlap?</th>
            </tr>
          </thead>
          <tbody>
            {tokens.map((tok, idx) => (
              <tr key={idx} style={{ borderBottom: '1px solid #e2e8f0' }}>
                <td style={{ padding: '0.5rem', color: '#64748b' }}>{tok.token_index}</td>
                <td style={{ padding: '0.5rem', fontWeight: 600 }}>{tok.word}</td>
                <td style={{ padding: '0.5rem' }}>
                  <input
                    type="number"
                    step="0.01"
                    disabled={!isEditable}
                    value={tok.start_time_seconds ?? ''}
                    placeholder="e.g. 0.45"
                    onChange={(e) => updateTokenField(idx, 'start_time_seconds', e.target.value === '' ? null : parseFloat(e.target.value))}
                    style={{ width: '70px', padding: '0.2rem', border: '1px solid #cbd5e1', borderRadius: '3px' }}
                  />
                </td>
                <td style={{ padding: '0.5rem' }}>
                  <input
                    type="number"
                    step="0.01"
                    disabled={!isEditable}
                    value={tok.end_time_seconds ?? ''}
                    placeholder="e.g. 0.85"
                    onChange={(e) => updateTokenField(idx, 'end_time_seconds', e.target.value === '' ? null : parseFloat(e.target.value))}
                    style={{ width: '70px', padding: '0.2rem', border: '1px solid #cbd5e1', borderRadius: '3px' }}
                  />
                </td>
                <td style={{ padding: '0.5rem' }}>
                  <select
                    disabled={!isEditable}
                    value={tok.script_category || 'english_latin'}
                    onChange={(e) => updateTokenField(idx, 'script_category', e.target.value as TokenScriptCategory)}
                    style={{ padding: '0.2rem', border: '1px solid #cbd5e1', borderRadius: '3px' }}
                  >
                    <option value="english_latin">English (Latin)</option>
                    <option value="tamil_romanized">Tamil (Romanized)</option>
                    <option value="tamil_unicode">Tamil (Unicode)</option>
                    <option value="numeric">Numeric</option>
                    <option value="mixed_or_other">Mixed / Other</option>
                    <option value="unintelligible">Unintelligible</option>
                  </select>
                </td>
                <td style={{ padding: '0.5rem' }}>
                  <select
                    disabled={!isEditable}
                    value={tok.certainty || 'not_annotated'}
                    onChange={(e) => updateTokenField(idx, 'certainty', e.target.value as AnnotationCertainty)}
                    style={{ padding: '0.2rem', border: '1px solid #cbd5e1', borderRadius: '3px' }}
                  >
                    <option value="not_annotated">Not Annotated</option>
                    <option value="verified">Verified (Clear)</option>
                    <option value="uncertain">Uncertain (Ambiguous)</option>
                    <option value="unintelligible">Unintelligible</option>
                  </select>
                </td>
                <td style={{ padding: '0.5rem', textAlign: 'center' }}>
                  <input
                    type="checkbox"
                    disabled={!isEditable}
                    checked={tok.is_overlapping ?? false}
                    onChange={(e) => updateTokenField(idx, 'is_overlapping', e.target.checked)}
                  />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {/* Action Buttons */}
      <div style={{ display: 'flex', gap: '0.75rem', flexWrap: 'wrap', marginBottom: '1.5rem' }}>
        {isEditable && (
          <button
            onClick={handleSaveDraft}
            disabled={loading}
            style={{ padding: '0.5rem 1rem', background: '#2563eb', color: '#fff', border: 'none', borderRadius: '4px', cursor: 'pointer', fontWeight: 600 }}
          >
            💾 Save Draft
          </button>
        )}

        {isEditable && activeSet && (
          <button
            onClick={handleSubmit}
            disabled={loading}
            style={{ padding: '0.5rem 1rem', background: '#0284c7', color: '#fff', border: 'none', borderRadius: '4px', cursor: 'pointer', fontWeight: 600 }}
          >
            📤 Submit for Review
          </button>
        )}

        {activeSet && activeSet.status === 'submitted' && (
          <div style={{ display: 'flex', gap: '0.5rem', alignItems: 'center', marginLeft: 'auto' }}>
            <input
              type="text"
              placeholder="Reviewer ID"
              value={reviewerId}
              onChange={(e) => setReviewerId(e.target.value)}
              style={{ padding: '0.3rem', borderRadius: '4px', border: '1px solid #cbd5e1', fontSize: '0.85rem' }}
            />
            <button
              onClick={() => handleReview('approved')}
              disabled={loading}
              style={{ padding: '0.5rem 0.8rem', background: '#16a34a', color: '#fff', border: 'none', borderRadius: '4px', cursor: 'pointer', fontWeight: 600 }}
            >
              ✅ Approve as Gold Reference
            </button>
            <button
              onClick={() => handleReview('revision_required')}
              disabled={loading}
              style={{ padding: '0.5rem 0.8rem', background: '#d97706', color: '#fff', border: 'none', borderRadius: '4px', cursor: 'pointer', fontWeight: 600 }}
            >
              🔄 Request Revisions
            </button>
            <button
              onClick={() => handleReview('rejected')}
              disabled={loading}
              style={{ padding: '0.5rem 0.8rem', background: '#dc2626', color: '#fff', border: 'none', borderRadius: '4px', cursor: 'pointer', fontWeight: 600 }}
            >
              ❌ Reject
            </button>
          </div>
        )}
      </div>

      {/* Inter-Annotator Agreement Section */}
      {comparisonReport && (
        <div style={{ marginTop: '1.5rem', padding: '1rem', background: '#ffffff', borderRadius: '6px', border: '1px solid #cbd5e1' }}>
          <h4 style={{ margin: '0 0 0.5rem 0', fontSize: '1rem', color: '#1e293b' }}>
            🤝 Inter-Annotator Concordance &amp; Agreement Report
          </h4>
          <p style={{ margin: '0 0 0.75rem 0', fontSize: '0.8rem', color: '#64748b' }}>
            {comparisonReport.status_reason}
          </p>

          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(180px, 1fr))', gap: '0.75rem', marginBottom: '1rem' }}>
            <div style={{ padding: '0.5rem', background: '#f8fafc', borderRadius: '4px', border: '1px solid #e2e8f0' }}>
              <div style={{ fontSize: '0.75rem', color: '#64748b' }}>Annotator Pair</div>
              <div style={{ fontWeight: 600, fontSize: '0.9rem' }}>{comparisonReport.annotator_ids.join(' vs ')}</div>
            </div>
            <div style={{ padding: '0.5rem', background: '#f8fafc', borderRadius: '4px', border: '1px solid #e2e8f0' }}>
              <div style={{ fontSize: '0.75rem', color: '#64748b' }}>Mean Start Delta</div>
              <div style={{ fontWeight: 600, fontSize: '0.9rem' }}>
                {comparisonReport.mean_absolute_start_diff_ms != null ? `${comparisonReport.mean_absolute_start_diff_ms} ms` : 'N/A'}
              </div>
            </div>
            <div style={{ padding: '0.5rem', background: '#f8fafc', borderRadius: '4px', border: '1px solid #e2e8f0' }}>
              <div style={{ fontSize: '0.75rem', color: '#64748b' }}>Within 50ms (Both Bounds)</div>
              <div style={{ fontWeight: 600, fontSize: '0.9rem' }}>
                {comparisonReport.percentage_within_50ms != null ? `${(comparisonReport.percentage_within_50ms * 100).toFixed(1)}%` : 'N/A'}
              </div>
            </div>
            <div style={{ padding: '0.5rem', background: '#f8fafc', borderRadius: '4px', border: '1px solid #e2e8f0' }}>
              <div style={{ fontSize: '0.75rem', color: '#64748b' }}>Within 100ms</div>
              <div style={{ fontWeight: 600, fontSize: '0.9rem' }}>
                {comparisonReport.percentage_within_100ms != null ? `${(comparisonReport.percentage_within_100ms * 100).toFixed(1)}%` : 'N/A'}
              </div>
            </div>
            <div style={{ padding: '0.5rem', background: '#f8fafc', borderRadius: '4px', border: '1px solid #e2e8f0' }}>
              <div style={{ fontSize: '0.75rem', color: '#64748b' }}>Categorical Disagreements</div>
              <div style={{ fontWeight: 600, fontSize: '0.9rem' }}>
                Certainty: {comparisonReport.certainty_disagreements} | Script: {comparisonReport.script_category_disagreements}
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
