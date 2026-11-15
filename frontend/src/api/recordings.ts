import apiClient from './client';

export type ParticipantConsentStatus =
  | 'sole_speaker'
  | 'participant_attested'
  | 'independently_verified'
  | 'pending'
  | 'other';

export type DecisionCategory =
  | 'proceed_cautiously'
  | 'verify_independently'
  | 'do_not_comply'
  | 'insufficient_evidence';

export interface ConsentRead {
  id: string;
  recording_id: string;
  uploader_confirmed: boolean;
  participant_consent_status: ParticipantConsentStatus;
  is_eligible_for_analysis: boolean;
  consent_timestamp: string;
  purpose: string;
  consent_statement: string;
  consenting_party: string | null;
  additional_metadata: Record<string, unknown> | null;
}

export interface RecordingUploadResponse {
  id: string;
  status: string;
  consent_id: string;
  participant_consent_status: ParticipantConsentStatus;
  is_eligible_for_analysis: boolean;
  message: string;
}

export interface TranscriptionRead {
  id: string;
  raw_text: string | null;
  created_at: string;
  updated_at: string;
}

export interface PolicyViolation {
  policy_id: string;
  policy_name: string;
  severity: string;
  explanation: string;
  linked_evidence_node_ids: string[];
}

export interface RequestedAction {
  action_type: string;
  description: string;
  target_beneficiary_or_account: string | null;
  financial_amount: number | null;
  financial_currency: string | null;
  stated_reason: string | null;
  is_irreversible: boolean;
}

export interface AnalysisResult {
  recording_id: string;
  decision: DecisionCategory;
  primary_reason: string;
  detailed_justifications: string[];
  policy_violations: PolicyViolation[];
  missing_evidence_items: string[];
  contradictions: string[];
  action_summaries: RequestedAction[];
  model_provider_used: string;
  evaluated_at: string;
}

export interface RecordingRead {
  id: string;
  original_filename: string;
  mime_type: string;
  file_size_bytes: number;
  consent_given: boolean;
  status: string;
  error_detail: string | null;
  created_at: string;
  updated_at: string;
  consent: ConsentRead | null;
  transcription: TranscriptionRead | null;
}

/**
 * Upload a consented audio recording.
 */
export async function uploadRecording(
  file: File,
  uploaderConfirmed: boolean,
  participantStatus: ParticipantConsentStatus = 'participant_attested',
  purpose: string = 'Personal Voice-to-Action Safety Analysis',
  consentingParty?: string
): Promise<RecordingUploadResponse> {
  const form = new FormData();
  form.append('file', file);
  form.append('uploader_confirmed', String(uploaderConfirmed));
  form.append('participant_consent_status', participantStatus);
  form.append('purpose', purpose);
  if (consentingParty) {
    form.append('consenting_party', consentingParty);
  }

  const { data } = await apiClient.post<RecordingUploadResponse>(
    '/recordings/upload',
    form,
    { headers: { 'Content-Type': 'multipart/form-data' } }
  );
  return data;
}

/**
 * Fetch recording metadata, consent information, and transcription status by ID.
 */
export async function getRecording(id: string): Promise<RecordingRead> {
  const { data } = await apiClient.get<RecordingRead>(`/recordings/${id}`);
  return data;
}

/**
 * Trigger or inspect contextual safety intelligence for a recording.
 */
export async function getRecordingAnalysis(id: string): Promise<AnalysisResult> {
  const { data } = await apiClient.get<AnalysisResult>(`/recordings/${id}/analysis`);
  return data;
}

/**
 * Trigger genuine Gnani Prisma v3.0 transcription for a consented recording.
 */
export async function transcribeRecording(id: string): Promise<RecordingRead> {
  const { data } = await apiClient.post<RecordingRead>(`/recordings/${id}/transcribe`);
  return data;
}
