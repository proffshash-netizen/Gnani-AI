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

export type TranscriptProvenance =
  | 'gnani_prisma_same_recording'
  | 'manually_authored'
  | 'user_supplied_external'
  | 'imported_transcript'
  | 'synthetic_test_data'
  | 'unknown';

export type TranscriptAudioCorrespondence =
  | 'verified_source_association'
  | 'unverified_correspondence'
  | 'contradictory_provenance'
  | 'not_assessed'
  | 'insufficient_evidence';

export type AlignmentClassification =
  | 'trust_eligible_alignment'
  | 'diagnostic_alignment'
  | 'rejected_alignment';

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
  transcript_provenance?: TranscriptProvenance;
  correspondence?: TranscriptAudioCorrespondence;
  classification?: AlignmentClassification;
  word_boundary_accuracy_assessed?: boolean;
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

export type WordBoundaryEvaluationStatus =
  | 'not_assessed'
  | 'ready_for_evaluation'
  | 'evaluated'
  | 'insufficient_reference_data'
  | 'failed';

export interface StratifiedAccuracyMetrics {
  category: string;
  total_tokens: number;
  annotated_tokens: number;
  eligible_tokens: number;
  mean_absolute_boundary_error_ms?: number | null;
  median_boundary_error_ms?: number | null;
  p90_boundary_error_ms?: number | null;
  max_boundary_error_ms?: number | null;
  percentage_within_50ms?: number | null;
  percentage_within_100ms?: number | null;
  percentage_within_200ms?: number | null;
  percentage_within_500ms?: number | null;
  status: WordBoundaryEvaluationStatus;
}

export interface WordBoundaryEvaluationDetail {
  recording_id: string;
  analysis_run_id: string;
  audio_sha256: string;
  evaluation_status: WordBoundaryEvaluationStatus;
  status_reason: string;
  alignment_coverage_ratio: number;
  human_annotation_coverage_ratio: number;
  total_transcript_tokens: number;
  aligned_tokens_count: number;
  human_annotated_tokens_count: number;
  accuracy_eligible_tokens_count: number;
  unsupported_or_unalignable_tokens_count: number;
  mean_absolute_start_error_ms?: number | null;
  mean_absolute_end_error_ms?: number | null;
  mean_absolute_boundary_error_ms?: number | null;
  median_boundary_error_ms?: number | null;
  p90_boundary_error_ms?: number | null;
  max_boundary_error_ms?: number | null;
  percentage_within_50ms?: number | null;
  percentage_within_100ms?: number | null;
  percentage_within_200ms?: number | null;
  percentage_within_500ms?: number | null;
  unsupported_tokens: string[];
  stratified_metrics: Record<string, StratifiedAccuracyMetrics>;
  speaker_evaluation?: {
    total_evaluated_tokens: number;
    correct_speaker_assignments: number;
    incorrect_speaker_assignments: number;
    unassigned_tokens: number;
    overlapping_tokens: number;
    unannotated_speaker_tokens: number;
    speaker_attribution_accuracy?: number | null;
    notes?: string | null;
  } | null;
}

export interface AlignmentRunDetail {
  id: string;
  analysis_run_id: string;
  status: AlignmentStatus;
  transcript_provenance: TranscriptProvenance;
  correspondence: TranscriptAudioCorrespondence;
  classification: AlignmentClassification;
  word_boundary_accuracy_assessed: boolean;
  aligned_token_count: number;
  unaligned_token_count: number;
  overlap_token_count: number;
  alignment_method: string;
  error_detail?: string | null;
  created_at: string;
}

/**
 * Retrieve transcript alignment run and trust gate status for an analysis run.
 */
export async function getRecordingAnalysisRunAlignment(
  recordingId: string,
  runId: string
): Promise<AlignmentRunDetail> {
  const { data } = await apiClient.get<AlignmentRunDetail>(
    `/recordings/${recordingId}/analysis-runs/${runId}/alignment`
  );
  return data;
}

/**
 * Retrieve human-verified word boundary evaluation report for an analysis run (Phase 4.9.9).
 */
export async function getRecordingAnalysisRunAlignmentEvaluation(
  recordingId: string,
  runId: string
): Promise<WordBoundaryEvaluationDetail> {
  const { data } = await apiClient.get<WordBoundaryEvaluationDetail>(
    `/recordings/${recordingId}/analysis-runs/${runId}/alignment/evaluation`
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

// ── Human Annotation Workbench Types & APIs (Phase 4.9.10) ──────────────────

export type TokenScriptCategory =
  | 'english_latin'
  | 'tamil_romanized'
  | 'tamil_unicode'
  | 'numeric'
  | 'mixed_or_other'
  | 'unintelligible';

export type AnnotationCertainty =
  | 'verified'
  | 'uncertain'
  | 'unintelligible'
  | 'not_annotated';

export type AnnotationSetStatus =
  | 'draft'
  | 'submitted'
  | 'under_review'
  | 'approved'
  | 'rejected'
  | 'revision_required';

export interface WordAnnotationRead {
  id: string;
  annotation_set_id: string;
  token_index: number;
  word: string;
  start_time_seconds?: number | null;
  end_time_seconds?: number | null;
  script_category: TokenScriptCategory;
  certainty: AnnotationCertainty;
  is_overlapping: boolean;
  speaker_label?: string | null;
  notes?: string | null;
}

export interface WordAnnotationCreate {
  token_index: number;
  word: string;
  start_time_seconds?: number | null;
  end_time_seconds?: number | null;
  script_category?: TokenScriptCategory;
  certainty?: AnnotationCertainty;
  is_overlapping?: boolean;
  speaker_label?: string | null;
  notes?: string | null;
}

export interface AnnotationSetRead {
  id: string;
  recording_id: string;
  transcription_id?: string | null;
  annotator_id: string;
  version: string;
  status: AnnotationSetStatus;
  audio_sha256: string;
  reviewer_id?: string | null;
  reviewer_notes?: string | null;
  methodology_notes?: string | null;
  created_at: string;
  updated_at: string;
  word_annotations: WordAnnotationRead[];
}

export interface AnnotationSetCreatePayload {
  annotator_id: string;
  version?: string;
  methodology_notes?: string | null;
  word_annotations: WordAnnotationCreate[];
}

export interface AnnotationSetUpdatePayload {
  version?: string;
  methodology_notes?: string | null;
  word_annotations?: WordAnnotationCreate[];
}

export interface AnnotationReviewActionPayload {
  reviewer_id: string;
  action: AnnotationSetStatus;
  reviewer_notes?: string | null;
}

export interface TokenAgreementComparison {
  token_index: number;
  word: string;
  annotator_a_id: string;
  annotator_b_id: string;
  annotator_a_bounds?: [number | null, number | null] | null;
  annotator_b_bounds?: [number | null, number | null] | null;
  annotator_a_certainty: AnnotationCertainty;
  annotator_b_certainty: AnnotationCertainty;
  annotator_a_script: TokenScriptCategory;
  annotator_b_script: TokenScriptCategory;
  annotator_a_overlap: boolean;
  annotator_b_overlap: boolean;
  start_diff_ms?: number | null;
  end_diff_ms?: number | null;
  duration_delta_ms?: number | null;
  within_50ms?: boolean | null;
  within_100ms?: boolean | null;
  within_200ms?: boolean | null;
  script_matches: boolean;
  certainty_matches: boolean;
  overlap_matches: boolean;
}

export interface InterAnnotatorComparisonReport {
  recording_id: string;
  audio_sha256: string;
  annotator_ids: string[];
  status: 'not_assessed' | 'computed' | 'mismatched_recording' | 'insufficient_common_tokens';
  status_reason: string;
  total_common_tokens: number;
  both_placed_tokens: number;
  one_placed_tokens: number;
  neither_placed_tokens: number;
  mean_absolute_start_diff_ms?: number | null;
  mean_absolute_end_error_ms?: number | null;
  mean_duration_delta_ms?: number | null;
  percentage_within_50ms?: number | null;
  percentage_within_100ms?: number | null;
  percentage_within_200ms?: number | null;
  script_category_disagreements: number;
  certainty_disagreements: number;
  overlap_flag_disagreements: number;
  token_comparisons: TokenAgreementComparison[];
}

/**
 * Get authenticated streaming URL for audio playback in the workbench.
 */
export function getRecordingAudioStreamUrl(recordingId: string): string {
  return `${apiClient.defaults.baseURL || '/api/v1'}/recordings/${recordingId}/audio`;
}

/**
 * Fetch authenticated audio via Authorization: Bearer header and return an object URL.
 * Avoids exposing Bearer tokens in URL query strings.
 */
export async function fetchRecordingAudioBlobUrl(recordingId: string): Promise<string> {
  const { data } = await apiClient.get<Blob>(`/recordings/${recordingId}/audio`, {
    responseType: 'blob',
  });
  return URL.createObjectURL(data);
}

/**
 * List annotation sets for a recording.
 */
export async function listAnnotationSets(
  recordingId: string,
  annotatorId?: string,
  status?: AnnotationSetStatus
): Promise<AnnotationSetRead[]> {
  const params: Record<string, string> = {};
  if (annotatorId) params.annotator_id = annotatorId;
  if (status) params.status = status;
  const { data } = await apiClient.get<AnnotationSetRead[]>(
    `/recordings/${recordingId}/annotations`,
    { params }
  );
  return data;
}

/**
 * Create a new draft annotation set.
 */
export async function createAnnotationSet(
  recordingId: string,
  payload: AnnotationSetCreatePayload
): Promise<AnnotationSetRead> {
  const { data } = await apiClient.post<AnnotationSetRead>(
    `/recordings/${recordingId}/annotations`,
    payload
  );
  return data;
}

/**
 * Get specific annotation set.
 */
export async function getAnnotationSet(
  recordingId: string,
  annotationId: string,
  currentAnnotatorId?: string
): Promise<AnnotationSetRead> {
  const params: Record<string, string> = {};
  if (currentAnnotatorId) params.current_annotator_id = currentAnnotatorId;
  const { data } = await apiClient.get<AnnotationSetRead>(
    `/recordings/${recordingId}/annotations/${annotationId}`,
    { params }
  );
  return data;
}

/**
 * Save draft edits.
 */
export async function updateAnnotationSet(
  recordingId: string,
  annotationId: string,
  payload: AnnotationSetUpdatePayload,
  annotatorId?: string
): Promise<AnnotationSetRead> {
  const headers: Record<string, string> = {};
  if (annotatorId) headers['X-Annotator-ID'] = annotatorId;
  const { data } = await apiClient.put<AnnotationSetRead>(
    `/recordings/${recordingId}/annotations/${annotationId}`,
    payload,
    { headers }
  );
  return data;
}

/**
 * Submit draft annotation set for formal review.
 */
export async function submitAnnotationSet(
  recordingId: string,
  annotationId: string,
  annotatorId?: string
): Promise<AnnotationSetRead> {
  const headers: Record<string, string> = {};
  if (annotatorId) headers['X-Annotator-ID'] = annotatorId;
  const { data } = await apiClient.post<AnnotationSetRead>(
    `/recordings/${recordingId}/annotations/${annotationId}/submit`,
    {},
    { headers }
  );
  return data;
}

/**
 * Lead / Peer review action on an annotation set.
 */
export async function reviewAnnotationSet(
  recordingId: string,
  annotationId: string,
  payload: AnnotationReviewActionPayload
): Promise<AnnotationSetRead> {
  const { data } = await apiClient.post<AnnotationSetRead>(
    `/recordings/${recordingId}/annotations/${annotationId}/review`,
    payload
  );
  return data;
}

/**
 * Compute inter-annotator agreement report.
 */
export async function getInterAnnotatorComparison(
  recordingId: string,
  annotatorA?: string,
  annotatorB?: string
): Promise<InterAnnotatorComparisonReport> {
  const params: Record<string, string> = {};
  if (annotatorA) params.annotator_a = annotatorA;
  if (annotatorB) params.annotator_b = annotatorB;
  const { data } = await apiClient.get<InterAnnotatorComparisonReport>(
    `/recordings/${recordingId}/annotations/comparison`,
    { params }
  );
  return data;
}
