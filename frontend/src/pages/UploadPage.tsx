import { useState, useRef } from 'react';
import type { FormEvent } from 'react';
import { useNavigate } from 'react-router-dom';
import { uploadRecording } from '../api/recordings';
import type { ParticipantConsentStatus } from '../api/recordings';

const ACCEPTED_TYPES = [
  'audio/wav', 'audio/x-wav', 'audio/mpeg', 'audio/mp4',
  'audio/ogg', 'audio/webm', 'audio/flac', 'audio/x-flac',
];

export default function UploadPage() {
  const navigate = useNavigate();
  const fileRef = useRef<HTMLInputElement>(null);
  const [uploaderConfirmed, setUploaderConfirmed] = useState(false);
  const [participantStatus, setParticipantStatus] = useState<ParticipantConsentStatus>('participant_attested');
  const [consentingParty, setConsentingParty] = useState('');
  const [purpose, setPurpose] = useState('Personal Voice-to-Action Safety Analysis');
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);

    const file = fileRef.current?.files?.[0];
    if (!file) { setError('Please select an audio file.'); return; }
    if (!uploaderConfirmed) { setError('Uploader must acknowledge and confirm the submission.'); return; }

    setSubmitting(true);
    try {
      const result = await uploadRecording(
        file,
        uploaderConfirmed,
        participantStatus,
        purpose,
        consentingParty.trim() || undefined
      );
      navigate(`/recordings/${result.id}`);
    } catch (err: unknown) {
      const msg =
        (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail
        ?? 'Upload failed. Ensure audio is decodable and the backend is running.';
      setError(msg);
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <main style={{ fontFamily: 'sans-serif', padding: '2rem', maxWidth: '580px' }}>
      <h1>Upload Recording</h1>
      <p>
        LUGIA analyses real, consented voice recordings only. Ensure both your own
        submission declaration and documented participant consent are verified.
      </p>
      <form onSubmit={handleSubmit} style={{ display: 'flex', flexDirection: 'column', gap: '1.2rem' }}>
        <label>
          <strong>Audio file</strong>
          <br />
          <input
            ref={fileRef}
            type="file"
            accept={ACCEPTED_TYPES.join(',')}
            required
            style={{ marginTop: '0.4rem' }}
          />
          <small style={{ display: 'block', color: '#666', marginTop: '0.2rem' }}>
            Accepted: WAV, MP3, OGG, FLAC, M4A, WebM (Max 100 MB). Verified by magic bytes & audio decoders.
          </small>
        </label>

        <label>
          <strong>Purpose of Recording Analysis</strong>
          <input
            type="text"
            value={purpose}
            onChange={(e) => setPurpose(e.target.value)}
            style={{ width: '100%', marginTop: '0.4rem', padding: '0.4rem' }}
          />
        </label>

        <label>
          <strong>Recorded Participants Consent Status</strong>
          <select
            value={participantStatus}
            onChange={(e) => setParticipantStatus(e.target.value as ParticipantConsentStatus)}
            style={{ width: '100%', marginTop: '0.4rem', padding: '0.4rem' }}
          >
            <option value="participant_attested">
              Participant consent attested by uploader (Self-reported; not independently verified)
            </option>
            <option value="independently_verified">
              Independently verified participant consent (Signed consent / documented agreement)
            </option>
            <option value="sole_speaker">
              Sole Speaker (Only the uploader is recorded)
            </option>
            <option value="pending">
              Pending / Unverified participant consent (Ineligible for analysis pipeline)
            </option>
            <option value="other">
              Other / Specialized legal basis (Ineligible for analysis pipeline)
            </option>
          </select>
          <small style={{ display: 'block', color: '#555', marginTop: '0.2rem' }}>
            Note: Pending or unverified consent will be stored for audit but will not proceed into analysis pipelines.
          </small>
        </label>

        <label>
          <strong>Consenting Party / Identification (Optional)</strong>
          <input
            type="text"
            placeholder="e.g. Self, or participant name/organization"
            value={consentingParty}
            onChange={(e) => setConsentingParty(e.target.value)}
            style={{ width: '100%', marginTop: '0.4rem', padding: '0.4rem' }}
          />
        </label>

        <label style={{ display: 'flex', alignItems: 'flex-start', gap: '0.5rem', background: '#fbfbfb', padding: '0.8rem', border: '1px solid #ddd', borderRadius: '4px' }}>
          <input
            type="checkbox"
            checked={uploaderConfirmed}
            onChange={(e) => setUploaderConfirmed(e.target.checked)}
            style={{ marginTop: '3px' }}
          />
          <span>
            <strong>Uploader Attestation:</strong> I confirm this audio is submitted for legitimate safety analysis and that the participant consent status selected above is true and accurate.
          </span>
        </label>

        {error && <p style={{ color: 'crimson' }}>⚠ {error}</p>}

        <button type="submit" disabled={submitting} style={{ padding: '0.7rem 1.4rem', cursor: 'pointer', fontWeight: 'bold' }}>
          {submitting ? 'Validating & Uploading…' : 'Upload & Validate Audio'}
        </button>
      </form>
    </main>
  );
}
