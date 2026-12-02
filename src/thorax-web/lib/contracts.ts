export type UserRole = 'doctor' | 'admin' | 'annotator' | 'technician';
export type SessionStatus = 'active' | 'findings_approved' | 'final';
export type StudyStatus = 'new' | 'in_progress' | 'awaiting_signoff' | 'preliminary' | 'final';
export type Priority = 'routine' | 'urgent';
export type Handoff = 'signoff' | 'preliminary';
export type Discrepancy = 'agree' | 'minor' | 'major';
export type View = 'PA' | 'AP' | 'LAT';
export type BoxCoordinates = [number, number, number, number];
export type ReviewAction = 'pending' | 'accepted' | 'edited' | 'rejected' | 'added';
export type ProviderMode = 'mock' | 'real';

export interface UserDTO {
  id: number;
  name: string;
  email: string;
  role: UserRole;
  is_active: boolean;
}

export interface AuthUser extends UserDTO {
  csrf_token: string;
  expires_at: string;
  /** Thorax backend only: the labeling queue is on (THORAX_LABELING). */
  labeling_enabled?: boolean;
}

export interface Page<T> {
  items: T[];
  next_cursor: string | null;
}

export interface PatientIdentity {
  id: number;
  code: string;
  name: string;
  birth_year: number | null;
  sex: string | null;
}

export interface PatientSummary extends PatientIdentity {
  study_count: number;
  /** Thorax backend only: has an urgent study not yet signed final. */
  has_urgent?: boolean;
}

export interface StudyDTO {
  id: number;
  patient_id: number;
  study_date: string;
  indication: string;
  image_count: number;
  status: StudyStatus;
  own_session_id: number | null;
  own_session_status: SessionStatus | null;
  /** Thorax backend only: an uploaded study nothing depends on yet, so it can be edited or deleted. */
  editable?: boolean;
  /** Thorax backend only: set at intake; a resident may release a preliminary report on an urgent study. */
  priority?: Priority;
}

export interface ImageDTO {
  id: number;
  study_id: number;
  view: View;
  width: number;
  height: number;
  sha256: string;
  media_type: 'image/png' | 'image/jpeg';
  content_url: string;
}

export interface StudyDetail extends StudyDTO {
  images: ImageDTO[];
}

export interface BoxDTO {
  id: number;
  image_id: number;
  bbox_xyxy: BoxCoordinates;
  label: string | null;
  note: string | null;
  source: 'ai' | 'doctor';
  review_action: ReviewAction;
  revision: number;
  deleted_at: string | null;
  ai_request_id: number | null;
}

export interface BoxSnapshot {
  box_id: number;
  revision: number;
  image_id: number;
  bbox_xyxy: BoxCoordinates;
}

export interface BoxCreate {
  image_id: number;
  bbox_xyxy: BoxCoordinates;
  label?: string | null;
  note?: string | null;
}

export type BoxPatch = Partial<Pick<BoxDTO, 'bbox_xyxy' | 'label' | 'note' | 'review_action'>>;

export interface FindingItem {
  id: string;
  text: string;
  location: string | null;
  image_id: number;
  source: 'ai' | 'doctor';
  action: ReviewAction;
  box_ids: number[];
}

export interface FindingsEdit {
  items: FindingItem[];
  no_abnormality_confirmed: boolean;
}

export interface FindingsDTO extends FindingsEdit {
  id: number;
  version: number;
  status: 'ai_proposed' | 'in_review' | 'approved';
  ai_items: FindingItem[];
  annotation_snapshot: BoxSnapshot[] | null;
  approved_by: number | null;
  approved_at: string | null;
}

export interface ReportNarrative {
  comparison: string;
  findings: string;
  impression: string;
  recommendation: string;
}

export interface ReportContent extends ReportNarrative {
  patient: PatientIdentity;
  study: {
    id: number;
    study_date: string;
    indication: string;
    image_ids: number[];
    analyzed_image_id: number | null;
  };
  source_item_ids: string[];
}

export interface ReportDTO {
  id: number;
  source?: 'doctor' | 'ai';
  findings_version: number;
  status: 'draft' | 'stale' | 'final';
  content: ReportContent;
  approved_by: number | null;
  approved_at: string | null;
  updated_at: string;
  /** Thorax backend only: the doctor's over-read grade of a released preliminary report. */
  discrepancy?: Discrepancy | null;
  /** Thorax backend only: the text as the resident released it, kept unchanged. */
  released_content?: ReportNarrative | null;
}

export interface MessageDTO {
  id: number;
  role: 'user' | 'assistant';
  text: string;
  image_id: number;
  box_id: number | null;
  box_snapshot: BoxSnapshot | null;
  model_version: string | null;
  latency_ms: number | null;
  created_at: string;
}

export type AICommand =
  | { operation: 'analyze'; image_id: number; retry_of?: number }
  | { operation: 'ask'; image_id: number; question: string; box_id?: number; model?: string; retry_of?: number }
  | { operation: 'draft_report'; findings_version: number; retry_of?: number };

export type AIStatus = 'queued' | 'running' | 'succeeded' | 'failed' | 'timed_out' | 'cancelled';

export interface ModelArtifact {
  id: string;
  version: string;
  sha256: string;
}

export interface AIProvenance {
  provider_mode: ProviderMode;
  model?: string | null;  // real AI: which model answered ("m1", "b1")
  vlm_artifact?: ModelArtifact | null;
  cv_artifact?: ModelArtifact | null;
  prompt_version?: string;
  preprocessing_version?: string;
  image_sha256?: string | null;
  history_report_ids?: number[];
  history_hashes?: string[];
  message_ids?: number[];
  box_snapshot?: BoxSnapshot | null;
  source_findings_version?: number | null;
  started_at?: string | null;
  completed_at?: string | null;
  latency_ms?: number | null;
  invocations?: unknown[];
}

export interface AIRequest {
  request_id: number;
  operation: AICommand['operation'];
  status: AIStatus;
  poll_url: string;
  session_revision: number;
  deadline_at: string;
  retry_of: number | null;
  error: { code: string; message: string; retryable: boolean } | null;
  provenance: AIProvenance;
  output_refs: { findings_version?: number; box_ids?: number[]; message_ids?: number[]; report_id?: number };
  submitted_input?: AICommand;
}

export interface Capabilities {
  provider_mode: ProviderMode;
  can_detect: boolean;
  can_ask_roi: boolean;
  models?: string[];  // real AI: the models Ask AI may use, M1 first; absent or [] in mock mode
  model_artifacts: ModelArtifact[];
}

export interface Blocker {
  gate: 'gate1' | 'gate2';
  code: string;
  resource_type: string;
  resource_id: string | number | null;
  message: string;
}

export interface SessionDTO {
  id: number;
  doctor_id: number;
  patient_id: number;
  study_id: number;
  status: SessionStatus;
  revision: number;
  /** Thorax backend only: a resident's reading handed to the doctors. */
  handoff?: Handoff | null;
  handoff_at?: string | null;
  critical_communicated_to?: string | null;
}

export interface HistoryReport {
  id: number;
  report_date: string;
  text: string;
}

export interface Workspace {
  session: SessionDTO;
  analyzed_image_id?: number | null;
  patient: PatientIdentity;
  study: StudyDTO;
  images: ImageDTO[];
  history: HistoryReport[];
  latest_findings: FindingsDTO | null;
  reports: ReportDTO[];
  boxes: BoxDTO[];
  messages: Page<MessageDTO>;
  live_request_id: number | null;
  latest_ai_request: AIRequest | null;
  initial_analysis?: AIRequest | null;
  preliminary_report: { image_id: number; text: string } | null;
  blockers: Blocker[];
  capabilities: Capabilities;
  /** Thorax backend only: the resident who prepared this reading. */
  prepared_by?: { id: number; name: string } | null;
}

export interface AuditEvent {
  id: number;
  type: string;
  created_at: string;
  user_id: number;
  data: Record<string, unknown>;
}

export interface AdminDoctor extends UserDTO {
  role: 'doctor' | 'annotator';
  assigned_patient_ids: number[];
}

export interface AdminPatient {
  id: number;
  code: string;
  assigned_doctor_ids: number[];
  // Shown to admins and technicians, who register patients (absent from the in-process mock's older shape).
  name?: string;
  birth_year?: number | null;
  sex?: string | null;
  last_study_date?: string | null;
}

export interface FixtureStatus {
  fixture_key: string;
  checksum: string;
  status: 'not_loaded' | 'loaded';
  patient_count: number;
  study_count: number;
  image_count: number;
}

export interface MutationReceipt {
  resource_type: 'doctor' | 'assignment' | 'fixture' | 'box' | 'findings' | 'report' | 'patient';
  resource_id: number | string;
  session_revision?: number;
}

export interface ErrorDetail {
  field: string;
  reason: string;
  value?: unknown;
}

export type LabelState = 'positive' | 'negative' | 'uncertain';
export type LabelTaskStatus = 'open' | 'in_progress' | 'submitted' | 'returned' | 'approved';

export interface LabelBox {
  region: string;
  finding: string;
  state: LabelState;
  bbox_xyxy: BoxCoordinates;
}

export interface LabelTask {
  id: number;
  image_id: number;
  status: LabelTaskStatus;
  revision: number;
  image: { id: number; view: View; width: number; height: number; content_url: string };
  role: 'labeler' | 'reviewer';
  can_edit: boolean;
  can_review: boolean;
  reviewer_edited: boolean;
  review_comment: string | null;
  boxes: LabelBox[];
  updated_at: string;
}

export interface LabelQueueRow { id: number; image_id: number; status: LabelTaskStatus; updated_at: string; review_comment?: string | null }

export interface LabelQueue {
  claimable_count?: number;
  my_tasks: LabelQueueRow[];
  to_review: LabelQueueRow[];
  counts: Record<LabelTaskStatus, number>;
}

export interface LabelVocabulary { version: string; status: string; regions: string[]; findings: string[]; states: LabelState[] }

// Admin console (real backend only)
export interface AdminUser extends UserDTO { created_at: string; last_sign_in_at: string | null; failed_sign_ins_24h: number; signed_in: boolean }
export interface AiPause { paused: boolean; changed_at: string | null; changed_by: string | null }
export interface ModelService { status: 'up' | 'down' | 'not_configured'; url: string | null }
export interface AdminOverview {
  users: Record<UserRole, { active: number; total: number }>;
  signed_in: number;
  catalog: { patients: number; studies: number; images: number };
  labeling: Record<LabelTaskStatus, number> | null; // null while labeling is off (THORAX_LABELING)
  labeling_enabled: boolean;
  over_reads?: Record<Discrepancy, number>; // how doctors graded residents' preliminary reports
  ai: AiPause & { requests: number; failed: number; model_service: ModelService };
  backend: { status: string; started_at: string };
}
export interface AiRequestRow { id: number; operation: string; status: string; model_version: string | null; error_code: string | null; latency_ms: number | null; created_at: string; user_name: string }
export interface AdminAi {
  items: AiRequestRow[];
  stats: { total: number; shown: number; failed: number; timed_out: number; average_ms: number | null; slowest_ms: number | null };
  pause: AiPause;
  model_service: ModelService;
}
export interface AnnotatorStats { id: number; name: string; is_active: boolean; in_progress: number; labeled: number; approved: number; times_returned: number; reviews: number; review_edits: number }
export interface AdminLabeling { counts: Record<LabelTaskStatus, number>; annotators: AnnotatorStats[]; approved_with_reviewer_changes: number; vocabulary: { version: string; verified: boolean; status: string } }
export interface AdminEvent { id: number; action: string; detail: string; created_at: string; actor_name: string; actor_role: UserRole }

// Case search (mirrors src/thorax_api/case_search.py)
export interface CaseConcept { id: string; label: string }
export interface PriorMatch {
  source: 'history' | 'reading';
  date: string;
  text: string;
  study_id: number | null;
  snippet: string | null;
  spans: number[][];
}
export interface CaseMatch {
  case_id: number;
  study_month: string;
  age_band: string | null;
  sex: string | null;
  findings: string[];
  impression: string;
  concepts: string[];
  snippet: string;
  spans: number[][];
  image: { view: View; width: number; height: number; media_type: string };
  patient?: { id: number; code: string; name: string }; // only for patients assigned to the caller
  study_date?: string;
}
export interface CaseSearchDTO { concepts: CaseConcept[]; prior: PriorMatch[]; cases: CaseMatch[] }
