export interface HealthStatus {
  status: string;
  app_name: string;
  environment: string;
  version: string;
  timestamp_utc: string;
  demo_mode: boolean;
  data_provider: 'demo' | 'live';
  tavily_configured: boolean;
  tavily_initialized: boolean;
  tavily_tested: boolean;
  tavily_last_test_succeeded: boolean | null;
  tavily_last_error_category: string | null;
  llm_provider: string;
  llm_configured: boolean;
  llm_initialized: boolean;
  llm_tested: boolean;
  llm_last_test_succeeded: boolean | null;
  llm_last_error_category: string | null;
  database_dialect: string;
  database_configured: boolean;
  database_reachable?: boolean;
  demo_companies_count?: number;
}

export interface ResearchPlanFilters {
  company_names: string[];
  geography: string[];
  industries: string[];
  employee_min: number | null;
  employee_max: number | null;
}

export interface ResearchPlanPreview {
  objective: string;
  filters: ResearchPlanFilters;
  target_company_count: number;
  person_roles: string[];
  required_evidence: string[];
  operations: string[];
  status: 'ready' | 'clarification_required' | 'unsupported';
  clarification_questions: string[];
  planner_mode: string;
}

export interface ResearchStepOut {
  id: string;
  step_order: number;
  operation_name: string;
  status: string;
  attempt_count: number;
  output_summary: Record<string, unknown> | null;
  error_category: string | null;
  error_message: string | null;
}

export interface ResearchJobResponse {
  id: string;
  prompt_text: string;
  status: string;
  plan: ResearchPlanPreview | null;
  clarification_questions: string[];
  result_count: number;
  summary_text: string | null;
  estimated_units: number;
  actual_units: number;
  usage_label: string;
  error_category: string | null;
  error_message: string | null;
  is_demo: boolean;
  steps: ResearchStepOut[];
  created_at: string;
}

export interface ResearchJobSummary {
  id: string;
  prompt_text: string;
  status: string;
  result_count: number;
  estimated_units: number;
  is_demo: boolean;
  created_at: string;
}

export interface ResearchJobListResponse {
  items: ResearchJobSummary[];
  page: number;
  page_size: number;
  total_items: number;
  total_pages: number;
}

export interface PersonSummary {
  id: string;
  full_name: string;
  role_title: string;
  role_category: string;
  seniority: string | null;
  email_status: string;
  is_decision_maker: boolean;
  is_demo: boolean;
}

export interface SignalSummary {
  id: string;
  signal_type: string;
  polarity: string;
  strength: number;
  freshness_days: number;
  source_reliability: number;
  summary: string;
  evidence_id: string | null;
  observed_at: string;
}

export interface GroundedClaim {
  claim: string;
  value: string;
  status: string;
  evidence_ids: string[];
}

export interface CompanyResultItem {
  id: string;
  name: string;
  domain: string;
  location: string;
  country: string;
  employee_range: string;
  industry: string;
  relevant_contact: string;
  contacts: PersonSummary[];
  icp_score: number | null;
  score_formula_version: string | null;
  signals: SignalSummary[];
  evidence_status: string;
  evidence_count: number;
  missing_claims: string[];
  has_conflicts: boolean;
  has_stale_evidence: boolean;
  grounded_claims: GroundedClaim[];
  fit_rationale: string;
  is_demo: boolean;
  demo_label: string;
}

export interface ResearchResultsResponse {
  research_id: string;
  status: string;
  is_demo: boolean;
  items: CompanyResultItem[];
  page: number;
  page_size: number;
  total_items: number;
  total_pages: number;
}

export interface EvidenceItem {
  id: string;
  entity_type: string;
  entity_id: string;
  claim_field: string;
  observed_value: string;
  source_url_or_id: string;
  source_name: string;
  retrieved_at: string;
  evidence_type: string;
  status: string;
  is_stale: boolean;
  age_days: number | null;
  confidence: number | null;
  supporting_excerpt: string | null;
  conflict_group: string | null;
  is_demo: boolean;
}

export interface ConflictGroup {
  claim_field: string;
  conflict_group: string | null;
  observations: EvidenceItem[];
}

export interface EntityEvidenceResponse {
  entity_id: string;
  entity_type: string;
  entity_name: string;
  is_demo: boolean;
  has_conflicts: boolean;
  has_stale_evidence: boolean;
  has_insufficient_evidence: boolean;
  observed_facts: EvidenceItem[];
  derived_observations: EvidenceItem[];
  conflicts: ConflictGroup[];
  missing_claims: string[];
  stale_evidence_ids: string[];
  claim_coverage: Record<string, string>;
  grounded_summary: string;
  evidence: EvidenceItem[];
}

export interface ScoreFactor {
  factor: string;
  label: string;
  awarded_points: number;
  max_points: number;
  status: string;
  rationale: string;
  evidence_ids: string[];
}

export interface EntityScoreResponse {
  entity_id: string;
  entity_name: string;
  score_type: string;
  total_score: number;
  max_possible_score: number;
  formula_version: string;
  is_derived: boolean;
  weights: Record<string, number>;
  factors: ScoreFactor[];
  signals: SignalSummary[];
  missing_inputs: string[];
  missing_input_policy: string;
  evidence_refs: string[];
  is_demo: boolean;
  generated_at: string;
}

export interface EnrichmentUnit {
  id: string;
  company_id: string;
  company_name: string;
  status: string;
  attempt_count: number;
  result_summary: string | null;
  error_category: string | null;
  error_message: string | null;
}

export interface EnrichmentJobResponse {
  id: string;
  research_job_id: string | null;
  operation_name: string;
  column_label: string;
  status: string;
  confirmed: boolean;
  total_units: number;
  completed_units: number;
  failed_units: number;
  skipped_units: number;
  estimated_usage_units: number;
  usage_label: string;
  units: EnrichmentUnit[];
}
