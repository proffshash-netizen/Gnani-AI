import { useEffect, useState } from 'react';
import { useParams, Link } from 'react-router-dom';
import {
  getRecording,
  getRecordingAnalysis,
  executeRecordingAnalysisWorkflow,
  transcribeRecording,
} from '../api/recordings';
import type { RecordingRead, AnalysisResult, DecisionCategory } from '../api/recordings';
import { AnnotationWorkbench } from '../components/AnnotationWorkbench';

const STATUS_LABELS: Record<string, string> = {
  pending: '⏳ Pending — awaiting speech processing',
  transcribing: '🔄 Processing transcription…',
  transcribed: '✅ Transcribed',
  analysing: '🔄 Safety analysis in progress…',
  complete: '✅ Analysis complete',
  failed: '❌ Processing failed',
};

const PARTICIPANT_STATUS_LABELS: Record<string, string> = {
  sole_speaker: 'Sole Speaker (Uploader Only)',
  participant_attested: 'Attested by Uploader (Self-Reported; Not Independently Verified)',
  independently_verified: 'Independently Verified (Documented / Signed Consent)',
  pending: 'Pending Participant Consent (Ineligible for Analysis)',
  other: 'Specialized / Other Basis (Ineligible for Analysis)',
};

const DECISION_BADGES: Record<DecisionCategory, { label: string; color: string; bg: string }> = {
  proceed_cautiously: {
    label: 'PROCEED CAUTIOUSLY',
    color: '#15803d',
    bg: '#dcfce7',
  },
  verify_independently: {
    label: 'VERIFY INDEPENDENTLY',
    color: '#b45309',
    bg: '#fef3c7',
  },
  do_not_comply: {
    label: 'DO NOT COMPLY',
    color: '#b91c1c',
    bg: '#fee2e2',
  },
  insufficient_evidence: {
    label: 'INSUFFICIENT EVIDENCE',
    color: '#4b5563',
    bg: '#f3f4f6',
  },
};

export default function RecordingDetailPage() {
  const { id } = useParams<{ id: string }>();
  const [recording, setRecording] = useState<RecordingRead | null>(null);
  const [analysis, setAnalysis] = useState<AnalysisResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [isAnalyzing, setIsAnalyzing] = useState<boolean>(false);

  useEffect(() => {
    if (!id) return;
    getRecording(id)
      .then((data) => {
        setRecording(data);
        getRecordingAnalysis(id)
          .then(setAnalysis)
          .catch(() => {
            // Analysis endpoint will return error if backend unready
          });
      })
      .catch(() => setError('Could not load recording. Check the backend service.'));
  }, [id]);

  if (error) return <main style={{ padding: '2rem', fontFamily: 'sans-serif' }}><p style={{ color: 'crimson' }}>⚠ {error}</p></main>;
  if (!recording) return <main style={{ padding: '2rem', fontFamily: 'sans-serif' }}><p>Loading recording details…</p></main>;

  const created = new Date(recording.created_at).toLocaleString();
  const consentTimestamp = recording.consent?.consent_timestamp
    ? new Date(recording.consent.consent_timestamp).toISOString() + ' (UTC)'
    : 'N/A';

  const isEligible = recording.consent?.is_eligible_for_analysis;

  // Analysis Lifecycle Stages:
  // 1. Recording uploaded (Done)
  // 2. Consent eligibility checked (Done)
  // 3. Transcription stage
  // 4. Contextual analysis stage
  // 5. Final recommendation
  const hasTranscript = Boolean(recording.transcription?.raw_text);

  return (
    <main style={{ fontFamily: 'sans-serif', padding: '2rem', maxWidth: '740px', lineHeight: '1.5' }}>
      <h1>Recording Details & Analysis Lifecycle</h1>

      {/* ── Visual Lifecycle Stepper ──────────────────────────── */}
      <section style={{ margin: '1.5rem 0', padding: '1rem', background: '#f8fafc', borderRadius: '8px', border: '1px solid #e2e8f0' }}>
        <h3 style={{ margin: '0 0 0.8rem 0' }}>Analysis Lifecycle</h3>
        <ol style={{ margin: 0, paddingLeft: '1.2rem', display: 'flex', flexDirection: 'column', gap: '0.4rem' }}>
          <li>
            <strong>1. Audio Upload:</strong> ✅ Validated file format, signature & stored.
          </li>
          <li>
            <strong>2. Consent Verification:</strong>{' '}
            {isEligible ? (
              <span style={{ color: '#15803d', fontWeight: 'bold' }}>✅ Authorized for analysis</span>
            ) : (
              <span style={{ color: '#b91c1c', fontWeight: 'bold' }}>⛔ Ineligible (Consent unverified or pending)</span>
            )}
          </li>
          <li>
            <strong>3. Speech Transcription:</strong>{' '}
            {hasTranscript ? (
              <span style={{ color: '#15803d' }}>✅ Transcribed</span>
            ) : (
              <span style={{ color: '#64748b' }}>⏳ Awaiting transcription (Gnani Prisma service inactive)</span>
            )}
          </li>
          <li>
            <strong>4. Contextual & Semantic Analysis:</strong>{' '}
            {analysis?.decision && analysis.decision !== 'insufficient_evidence' ? (
              <span style={{ color: '#15803d' }}>✅ Assessed</span>
            ) : (
              <span style={{ color: '#64748b' }}>
                {analysis?.model_provider_used === 'none'
                  ? '⏳ Awaiting semantic reasoning model (Gnani Evon inactive)'
                  : '⏳ Awaiting inputs'}
              </span>
            )}
          </li>
          <li>
            <strong>5. Transparent Recommendation:</strong>{' '}
            {analysis?.decision ? (
              <span style={{ fontWeight: 'bold', color: DECISION_BADGES[analysis.decision].color }}>
                {DECISION_BADGES[analysis.decision].label}
              </span>
            ) : (
              <span style={{ color: '#64748b' }}>Pending evaluation</span>
            )}
          </li>
        </ol>
      </section>

      {/* ── Transparent Decision Recommendation ──────────────── */}
      {analysis && (
        <section
          style={{
            margin: '1.5rem 0',
            padding: '1.2rem',
            background: DECISION_BADGES[analysis.decision].bg,
            borderLeft: `6px solid ${DECISION_BADGES[analysis.decision].color}`,
            borderRadius: '6px',
          }}
        >
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
            <h2 style={{ margin: 0, color: DECISION_BADGES[analysis.decision].color }}>
              Recommendation: {DECISION_BADGES[analysis.decision].label}
            </h2>
            <small style={{ color: '#475569' }}>Provider: <code>{analysis.model_provider_used}</code></small>
          </div>
          <p style={{ marginTop: '0.8rem', fontSize: '1.05rem', fontWeight: '500' }}>
            {analysis.primary_reason}
          </p>

          {/* Policy Violations */}
          {analysis.policy_violations.length > 0 && (
            <div style={{ marginTop: '0.8rem' }}>
              <strong>Triggered Safety Policies:</strong>
              <ul style={{ margin: '0.4rem 0', paddingLeft: '1.2rem' }}>
                {analysis.policy_violations.map((pv) => (
                  <li key={pv.policy_id} style={{ color: '#b91c1c' }}>
                    <strong>[{pv.severity.toUpperCase()}] {pv.policy_name}:</strong> {pv.explanation}
                  </li>
                ))}
              </ul>
            </div>
          )}

          {/* Missing Evidence / Uncertainty Disclosures */}
          {analysis.missing_evidence_items.length > 0 && (
            <div style={{ marginTop: '0.8rem' }}>
              <strong>Missing Supporting Evidence / Uncertainty:</strong>
              <ul style={{ margin: '0.4rem 0', paddingLeft: '1.2rem' }}>
                {analysis.missing_evidence_items.map((item, idx) => (
                  <li key={idx} style={{ color: '#475569' }}>{item}</li>
                ))}
              </ul>
            </div>
          )}

          {/* Detailed Justifications */}
          {analysis.detailed_justifications.length > 0 && (
            <div style={{ marginTop: '0.8rem' }}>
              <strong>Assessment Factors:</strong>
              <ul style={{ margin: '0.4rem 0', paddingLeft: '1.2rem' }}>
                {analysis.detailed_justifications.map((just, idx) => (
                  <li key={idx}>{just}</li>
                ))}
              </ul>
            </div>
          )}

          {/* ── Diarization & Speaker Attribution Section ────────────────── */}
          {analysis.diarization && (
            <div style={{ marginTop: '1.2rem', padding: '0.8rem', background: '#ffffff', borderRadius: '4px', border: '1px solid #cbd5e1' }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                <strong>Acoustic Diarization ({analysis.diarization.provider})</strong>
                <span style={{ fontSize: '0.85rem', color: analysis.diarization.status === 'completed' ? '#15803d' : '#b45309', fontWeight: 'bold' }}>
                  Status: {analysis.diarization.status.toUpperCase()}
                </span>
              </div>
              <p style={{ margin: '0.4rem 0 0.6rem 0', fontSize: '0.9rem', color: '#475569' }}>
                Model: <code>{analysis.diarization.model}</code> | Distinct Acoustic Clusters: <strong>{analysis.diarization.speaker_count ?? 0}</strong>
                {analysis.diarization.segments.some((s) => s.is_overlap) && (
                  <span style={{ marginLeft: '0.8rem', color: '#b45309', fontWeight: '500' }}>⚠ Overlapping Speech Detected</span>
                )}
              </p>
              {analysis.diarization.segments.length > 0 ? (
                <div style={{ display: 'flex', flexDirection: 'column', gap: '0.3rem', maxHeight: '180px', overflowY: 'auto' }}>
                  {analysis.diarization.segments.map((seg, sIdx) => (
                    <div
                      key={sIdx}
                      style={{
                        display: 'flex',
                        justifyContent: 'space-between',
                        padding: '0.3rem 0.6rem',
                        background: seg.is_overlap ? '#fef3c7' : '#f8fafc',
                        borderRadius: '3px',
                        fontSize: '0.85rem',
                        fontFamily: 'monospace',
                      }}
                    >
                      <span>
                        <strong>{seg.speaker_id}</strong>: {seg.start_time_seconds.toFixed(2)}s – {seg.end_time_seconds.toFixed(2)}s ({seg.duration_seconds.toFixed(2)}s)
                      </span>
                      <span style={{ color: seg.is_overlap ? '#b45309' : '#64748b' }}>
                        {seg.is_overlap ? 'OVERLAPPING' : seg.attribution_status}
                      </span>
                    </div>
                  ))}
                </div>
              ) : (
                <p style={{ margin: '0.4rem 0', fontSize: '0.85rem', color: '#64748b' }}>
                  {analysis.diarization.error_detail || 'No acoustic speaker segments detected.'}
                </p>
              )}
              <small style={{ display: 'block', marginTop: '0.5rem', color: '#94a3b8', fontSize: '0.75rem' }}>
                * Note: Speaker labels represent acoustic voice clusters (not verified legal identities).
              </small>
            </div>
          )}

          {/* ── Transcript-Audio Alignment & Trust Gate Section (Phase 4.9.7) ─ */}
          {analysis.alignment && (
            <div style={{ marginTop: '1.2rem', padding: '0.8rem', background: '#ffffff', borderRadius: '4px', border: '1px solid #cbd5e1' }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                <strong>Transcript-to-Speaker Alignment ({analysis.alignment.provider})</strong>
                <span style={{
                  fontSize: '0.85rem',
                  fontWeight: 'bold',
                  color: analysis.alignment.classification === 'trust_eligible_alignment' ? '#15803d' : '#b45309'
                }}>
                  {analysis.alignment.classification === 'trust_eligible_alignment' ? '🛡 TRUST-ELIGIBLE ALIGNMENT' : '⚠ DIAGNOSTIC ALIGNMENT ONLY'}
                </span>
              </div>
              <p style={{ margin: '0.4rem 0 0.4rem 0', fontSize: '0.9rem', color: '#475569' }}>
                Status: <code>{analysis.alignment.status}</code> | Token Coverage: <strong>{analysis.alignment.coverage_ratio !== null ? `${(analysis.alignment.coverage_ratio * 100).toFixed(1)}%` : 'N/A'}</strong>
              </p>
              <div style={{ margin: '0.4rem 0', padding: '0.5rem', background: '#f8fafc', borderRadius: '4px', fontSize: '0.85rem', borderLeft: '3px solid #0284c7' }}>
                <div><strong>Transcript Source:</strong> {analysis.alignment.transcript_provenance === 'gnani_prisma_same_recording' ? 'Prisma transcript — associated with this recording' : (analysis.alignment.transcript_provenance || 'Unknown origin')}</div>
                <div><strong>Recording Association:</strong> {analysis.alignment.correspondence === 'verified_source_association' ? '✅ Verified source association (persisted transcription record)' : '⚠ Unverified / unassessed transcript correspondence'}</div>
                <div style={{ color: '#475569', marginTop: '0.4rem', padding: '0.4rem', background: '#f1f5f9', borderRadius: '3px' }}>
                  <strong>Word-Boundary Accuracy:</strong> <em>Not assessed — verified reference annotations unavailable.</em>
                  <div style={{ fontSize: '0.78rem', color: '#64748b', marginTop: '0.2rem' }}>
                    Alignment coverage ({analysis.alignment.coverage_ratio !== null ? `${(analysis.alignment.coverage_ratio * 100).toFixed(1)}%` : 'N/A'}) represents acoustic placement coverage of supplied tokens, distinct from empirical boundary timing accuracy.
                  </div>
                </div>
              </div>
            </div>
          )}

          <small style={{ display: 'block', marginTop: '1rem', color: '#64748b' }}>
            * Note: LUGIA provides advisory trust recommendations. The user always makes the final decision. LUGIA never executes financial transactions.
          </small>
        </section>
      )}

      {/* ── Workflow Action Trigger ───────────────────────────── */}
      {isEligible && hasTranscript && (
        <section style={{ margin: '1rem 0', display: 'flex', gap: '1rem', alignItems: 'center' }}>
          <button
            disabled={isAnalyzing}
            onClick={() => {
              if (!id) return;
              setIsAnalyzing(true);
              setError(null);
              executeRecordingAnalysisWorkflow(id)
                .then((res) => {
                  setAnalysis(res);
                  setIsAnalyzing(false);
                })
                .catch((err) => {
                  setIsAnalyzing(false);
                  const msg = err.response?.data?.detail || err.message || 'Analysis workflow failed';
                  setError(`Analysis Error: ${msg}`);
                });
            }}
            style={{
              padding: '0.6rem 1.2rem',
              backgroundColor: isAnalyzing ? '#94a3b8' : '#0f766e',
              color: 'white',
              border: 'none',
              borderRadius: '5px',
              cursor: isAnalyzing ? 'not-allowed' : 'pointer',
              fontWeight: '600',
              fontSize: '0.95rem',
            }}
          >
            {isAnalyzing ? 'Running Diarization & Safety Analysis…' : '⚡ Run Full Diarization & Safety Workflow'}
          </button>
          {isAnalyzing && <span style={{ color: '#0f766e', fontSize: '0.9rem' }}>Executing pyannote sidecar on WSL2…</span>}
        </section>
      )}

      {/* ── Metadata Table ────────────────────────────────────── */}
      <h2>File & Audit Metadata</h2>
      <table style={{ borderCollapse: 'collapse', width: '100%' }}>
        <tbody>
          {[
            ['Recording ID', recording.id],
            ['Original File', recording.original_filename],
            ['Verified MIME Type', recording.mime_type],
            ['File Size', `${(recording.file_size_bytes / 1024).toFixed(1)} KB`],
            ['Uploaded At', created],
            ['Status', STATUS_LABELS[recording.status] ?? recording.status],
          ].map(([label, value]) => (
            <tr key={label} style={{ borderBottom: '1px solid #eee' }}>
              <td style={{ padding: '0.5rem 0.8rem', fontWeight: 'bold', whiteSpace: 'nowrap', width: '200px' }}>{label}</td>
              <td style={{ padding: '0.5rem 0.8rem' }}>{value}</td>
            </tr>
          ))}
        </tbody>
      </table>

      {/* ── Consent Audit Section ─────────────────────────────── */}
      <section style={{ marginTop: '1.5rem', padding: '1.2rem', background: '#f8f9fa', borderRadius: '6px', border: '1px solid #e2e8f0' }}>
        <h3>Verified Consent & Audit Record</h3>
        <p><strong>Uploader Attestation:</strong> {recording.consent?.uploader_confirmed ? '✅ Attested by Uploader' : '❌ Unconfirmed'}</p>
        <p>
          <strong>Participant Consent Classification:</strong>{' '}
          <span style={{ fontWeight: 'bold', color: isEligible ? '#15803d' : '#b45309' }}>
            {PARTICIPANT_STATUS_LABELS[recording.consent?.participant_consent_status || ''] || recording.consent?.participant_consent_status}
          </span>
        </p>
        <p>
          <strong>Pipeline Authorization:</strong>{' '}
          {isEligible ? (
            <span style={{ color: '#15803d', fontWeight: 'bold' }}>✅ Authorized for Safety Analysis</span>
          ) : (
            <span style={{ color: '#b91c1c', fontWeight: 'bold' }}>⛔ Blocked from Analysis Pipeline (Consent Pending / Unverified)</span>
          )}
        </p>
        <p><strong>Server Timestamp:</strong> <code>{consentTimestamp}</code></p>
        <p><strong>Purpose:</strong> {recording.consent?.purpose || 'Safety Analysis'}</p>
        {recording.consent?.consenting_party && (
          <p><strong>Consenting Party:</strong> {recording.consent.consenting_party}</p>
        )}
        <p><strong>Recorded Statement:</strong> <em>"{recording.consent?.consent_statement}"</em></p>
      </section>

      {/* ── Transcription Section ─────────────────────────────── */}
      <section style={{ marginTop: '1.5rem' }}>
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
          <h2>Transcription</h2>
          {!recording.transcription?.raw_text && isEligible && (
            <button
              onClick={() => {
                setError(null);
                transcribeRecording(recording.id)
                  .then((updated) => {
                    setRecording(updated);
                    getRecordingAnalysis(recording.id).then(setAnalysis).catch(() => {});
                  })
                  .catch((err) => {
                    const msg = err.response?.data?.detail || err.message || 'Transcription failed';
                    setError(`Prisma Transcription: ${msg}`);
                  });
              }}
              style={{
                padding: '0.4rem 0.8rem',
                backgroundColor: '#2563eb',
                color: 'white',
                border: 'none',
                borderRadius: '4px',
                cursor: 'pointer',
                fontWeight: '500',
              }}
            >
              Request Prisma Transcription
            </button>
          )}
        </div>
        {recording.transcription?.raw_text ? (
          <pre style={{ background: '#f5f5f5', padding: '1rem', borderRadius: '4px', whiteSpace: 'pre-wrap' }}>
            {recording.transcription.raw_text}
          </pre>
        ) : (
          <div style={{ padding: '1rem', background: '#f8fafc', borderRadius: '4px', border: '1px dashed #cbd5e1', color: '#64748b' }}>
            No transcript available. Gnani Prisma v3.0 STT is ready to process consented recordings once activated in backend/.env.
          </div>
        )}

        {/* Phase 4.9.10 Human Annotation Workbench */}
        <AnnotationWorkbench
          recordingId={recording.id}
          transcriptText={recording.transcription?.raw_text}
        />
      </section>

      {/* Human Ground-Truth Annotation Workbench (Phase 4.9.10) */}
      <AnnotationWorkbench
        recordingId={recording.id}
        transcriptText={recording.transcription?.raw_text}
      />

      <p style={{ marginTop: '2rem' }}>
        <Link to="/upload">← Upload another recording</Link>
      </p>
    </main>
  );
}
