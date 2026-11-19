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

export type ActionType =
  | 'transfer_funds'
  | 'disclose_credential_or_otp'
  | 'install_remote_software'
  | 'modify_security_settings'
  | 'purchase_gift_card_or_crypto'
  | 'independent_verification_request'
  | 'general_inquiry_or_conversation'
  | 'payment_discussion'
  | 'other_action'
  | 'unknown';

export type EvidenceAttribution =
  | 'direct_narrator_statement'
  | 'narrator_reported_third_party_statement'
  | 'narrator_interpretation'
  | 'narrator_question_or_intention'
  | 'independently_verified_external_evidence';

export type VerificationStatus =
  | 'not_assessed'
  | 'not_provided'
  | 'pending'
  | 'inconclusive'
  | 'independently_verified'
  | 'failed';

export type DiarizationStatus =
  | 'not_started'
  | 'processing'
  | 'completed'
  | 'unavailable'
  | 'failed';

export type AlignmentStatus =
  | 'aligned'
  | 'partially_aligned'
  | 'unaligned'
  | 'ambiguous'
  | 'unavailable'
  | 'failed';

export type SpeakerAttributionStatus =
  | 'confirmed_local_speaker'
  | 'ambiguous_speaker'
  | 'overlapping_speech'
  | 'unaligned_speech'
  | 'narrator_reported'
  | 'direct_speaker';

export type EvidenceType =
  | 'audio_recording'
  | 'transcript_segment'
  | 'speaker_turn'
  | 'extracted_claim'
  | 'requested_action'
  | 'conversation_event'
  | 'verification_result'
  | 'safety_policy'
  | 'grounded_evidence';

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
  action_type: ActionType;
  description: string;
  target_beneficiary_or_account: string | null;
  financial_amount: number | null;
  financial_currency: string | null;
  stated_reason: string | null;
  is_irreversible: boolean;
  attribution?: EvidenceAttribution;
  verification_status?: VerificationStatus;
}

export interface EvidenceNode {
  node_id: string;
  evidence_type: EvidenceType;
  reference_id: string;
  description: string;
  timestamp: string;
  confidence_or_strength: number | null;
  metadata: Record<string, unknown>;
}

export interface EvidenceEdge {
  source_node_id: string;
  target_node_id: string;
  relationship: string;
}

export interface DiarizationSegmentRead {
  segment_id: string;
  recording_id: string;
  speaker_id: string;
  start_time_seconds: number;
  end_time_seconds: number;
  duration_seconds: number;
  attribution_status: SpeakerAttributionStatus;
  confidence: number | null;
  is_overlap: boolean;
  provider: string;
}

export interface DiarizationRead {
  id: string;
  recording_id: string;
  provider: string;
  model: string;
  status: DiarizationStatus;
  audio_duration_seconds: number | null;
  processing_time_seconds: number | null;
  speaker_count: number | null;
  segments: DiarizationSegmentRead[];
  error_detail: string | null;
  created_at: string;
  updated_at: string;
}

export interface AlignedTokenRead {
  token: string;
  start_time_seconds: number | null;
  end_time_seconds: number | null;
  speaker_id: string | null;
  alignment_status: AlignmentStatus;
  confidence: number | null;
}

export interface AlignmentRead {
  id: string;
  recording_id: string;
  transcription_id: string;
  diarization_id: string | null;
  provider: string;
  model: string;
  status: AlignmentStatus;
  aligned_tokens: AlignedTokenRead[];
  coverage_ratio: number | null;
  error_detail: string | null;
  created_at: string;
  updated_at: string;
}

export interface AnalysisResult {
  recording_id: string;
  analysis_run_id?: string;
  decision: DecisionCategory;
  primary_reason: string;
  detailed_justifications: string[];
  policy_violations: PolicyViolation[];
  missing_evidence_items: string[];
  contradictions: string[];
  action_summaries: RequestedAction[];
  evidence_nodes?: EvidenceNode[];
  evidence_edges?: EvidenceEdge[];
  model_provider_used: string;
  evaluated_at: string;
  transcription?: Record<string, unknown> | null;
  diarization?: DiarizationRead | null;
  alignment?: AlignmentRead | null;
}

export interface AnalysisRunSummary {
  id: string;
  recording_id: string;
  status: string;
  idempotency_key?: string | null;
  decision?: DecisionCategory | null;
  explanation?: string | null;
  duration_ms?: number | null;
  created_at: string;
  completed_at?: string | null;
}

export interface DiarizationSegmentRecord {
  id: string;
  segment_index: number;
  speaker_id: string;
  start_time: number;
  end_time: number;
  confidence?: number | null;
  is_overlapping: boolean;
  attribution_status: string;
}

export interface DiarizationRunDetail {
  id: string;
  analysis_run_id: string;
  provider: string;
  status: string;
  speaker_count: number;
  has_overlap: boolean;
  execution_time_ms?: number | null;
  model_version?: string | null;
  error_detail?: string | null;
  created_at: string;
  segments: DiarizationSegmentRecord[];
}

export interface EvidenceNodeRecord {
  id: string;
  node_key: string;
  node_type: string;
  label: string;
  description?: string | null;
  attribution: string;
  confidence: number;
  extra_properties?: Record<string, unknown> | null;
}

export interface EvidenceEdgeRecord {
  id: string;
  source_key: string;
  target_key: string;
  relation_type: string;
  weight: number;
  rationale?: string | null;
}

export interface EvidenceGraphDetail {
  analysis_run_id: string;
  nodes: EvidenceNodeRecord[];
  edges: EvidenceEdgeRecord[];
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
 * Inspect existing contextual safety intelligence for a recording (Read-Only).
 */
export async function getRecordingAnalysis(id: string): Promise<AnalysisResult> {
  const { data } = await apiClient.get<AnalysisResult>(`/recordings/${id}/analysis`);
  return data;
}

/**
 * Trigger complete automated analysis workflow with speaker diarization & alignment.
 */
export async function executeRecordingAnalysisWorkflow(
  id: string,
  idempotencyKey?: string
): Promise<AnalysisResult> {
  const url = idempotencyKey
    ? `/recordings/${id}/analysis?idempotency_key=${encodeURIComponent(idempotencyKey)}`
    : `/recordings/${id}/analysis`;
  const { data } = await apiClient.post<AnalysisResult>(url);
  return data;
}

/**
 * List historical analysis runs for a recording.
 */
export async function listRecordingAnalysisRuns(
  id: string,
  limit: number = 50,
  offset: number = 0
): Promise<AnalysisRunSummary[]> {
  const { data } = await apiClient.get<AnalysisRunSummary[]>(
    `/recordings/${id}/analysis-runs?limit=${limit}&offset=${offset}`
  );
  return data;
}

/**
 * Retrieve full details of a specific historical analysis run.
 */
export async function getRecordingAnalysisRun(
  recordingId: string,
  runId: string
): Promise<AnalysisResult> {
  const { data } = await apiClient.get<AnalysisResult>(
    `/recordings/${recordingId}/analysis-runs/${runId}`
  );
  return data;
}

/**
 * Retrieve diarization details and segments for an analysis run.
 */
export async function getRecordingAnalysisRunDiarization(
  recordingId: string,
  runId: string
): Promise<DiarizationRunDetail> {
  const { data } = await apiClient.get<DiarizationRunDetail>(
    `/recordings/${recordingId}/analysis-runs/${runId}/diarization`
  );
  return data;
}

/**
 * Retrieve evidence provenance graph nodes and edges for an analysis run.
 */
export async function getRecordingAnalysisRunEvidence(
  recordingId: string,
  runId: string
): Promise<EvidenceGraphDetail> {
  const { data } = await apiClient.get<EvidenceGraphDetail>(
    `/recordings/${recordingId}/analysis-runs/${runId}/evidence`
  );
  return data;
}

/**
 * Trigger genuine Gnani Prisma v3.0 transcription for a consented recording.
 */
export async function transcribeRecording(id: string): Promise<RecordingRead> {
  const { data } = await apiClient.post<RecordingRead>(`/recordings/${id}/transcribe`);
  return data;
}

/**
 * Permanently delete a recording, audio file, and derived consent/transcription data.
 */
export async function deleteRecording(id: string): Promise<void> {
  await apiClient.delete(`/recordings/${id}`);
}
