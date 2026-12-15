/** Server-owned financial projection. Decimal money never crosses this boundary as a number. */
export type ReportKind = 'cash-flow' | 'operating-result' | 'obligations';
export type Kind = ReportKind | 'dashboard';
export type Amount = string | null;
export type ReportStatus = 'complete' | 'incomplete' | 'unreconciled';
export type CanonicalQuery = Record<string, string | string[]>;
export type AccountOption = {id:string; name:string; currency:string; state:string};
export type Scope = {
 organization_id:string; organization_name:string; account_ids:string[]; account_scope:string;
 account_options:AccountOption[]; account_options_truncated:boolean; timezone:string; from:string; to_exclusive:string;
 start:string; end_exclusive:string; partial_day:boolean; known_at:string; data_revision:number;
 base_currency:string; base_minor_units:number; display:'native'|'base_flow'; bucket:'day'|'week'|'month';
 comparison:'none'|'previous'; as_of:string; policy:string; currency_mode:string; algorithm:string; check_ids:string[];
};
export type Flow={
 currency?:string; minor_units:number; known_count:number; missing_count:number;
 inflows:Amount; outflows:Amount; net:Amount; internal_net:Amount; translation_effect?:Amount;
 external_known:{inflows:Amount;outflows:Amount;net:Amount}; nature:Record<string,Amount>;
 operating_known:{revenue:Amount;expense:Amount;surplus:Amount;margin_percent:Amount;complete:boolean};
};
export type NativeFlow=Flow & {opening:Amount; stock_entered:Amount; closing:Amount; reconciliation_complete:boolean};
export type AccountRow={
 account_id:string;name:string;currency:string;minor_units:number;state:string;applicable_from:string|null;opened_during_period?:boolean;
 opening?:Amount;stock_entered?:Amount;inflows?:Amount;outflows?:Amount;net?:Amount;closing?:Amount;count?:number|null;
 issues?:string[];affected_postings?:Record<string,number>;check?:null|{
  id:string;fingerprint:string;status:string;coverage:string;observed_closing:Amount;variance:Amount;reviewed:boolean;stale:boolean;report_stale:boolean
 };
 coverage_detail?:null|{period_start:string;period_end:string;state:string;gap_count:number|null;gaps:{period_start:string;period_end:string}[];declaration_count:number|null;source_count:number|null;reason_codes:string[];known_at:string|null;reviewed_at:string|null};
};
export type CategoryRow={
 category_id:string|null;name:string|null;revision:number|null;kind:string;group:'native'|'base_flow';
 currency:string;minor_units:number;posting_count:number;missing_count:number;signed_amount:Amount;
};
export type PeriodBucket={key:string;from:string;to_exclusive:string;start:string;end_exclusive:string;status:string;native:Record<string,Flow>;base_flow:Flow|null};
export type Commitment={id:string;direction:string;counterparty:string;currency:string;minor_units:number;total_amount:string;
 outstanding_amount:Amount;settled_amount:string;due_on:string|null;issued_on:string|null;status:string;revision:number;overdue:boolean;aging_band?:string};
export type AgingGroup={direction:string;currency:string;minor_units:number;count:number;face_amount:string;
 cancelled_face_amount:string;settled_amount:string;outstanding_amount:string;overdue_amount:string;upcoming_amount:string;
 aging:{band:string;count:number;amount:string}[]};
export type Comparison={from:string|null;to_exclusive:string|null;start:string|null;end_exclusive:string|null;status:string;issues:string[];
 native:Record<string,Flow>;base_flow:Flow|null;delta:Record<string,{amount:Amount;percent:Amount;reason:string|null}>};
export type Projection={
 report_type:Kind;scope:Scope;fingerprint:string;status:ReportStatus;issues:string[];accounts:AccountRow[];
 native:Record<string,NativeFlow>;base_flow:Flow|null;buckets:PeriodBucket[];categories:CategoryRow[];
 obligations:null|{as_of:string;scope:'organization';count:number;groups:AgingGroup[];items:Commitment[];upcoming?:Commitment[]};
 comparison:Comparison|null;activity:{transaction_id:string;account_id:string;effective_at:string;native_amount:string;currency:string;source_type:string;provider_lineage?:import('./banking').Lineage}[];
 evidence_count:number;
};
export type ReportDocument=Projection & {query:CanonicalQuery;report_token:string};
export type ReportScope=Scope;
export type FrozenReport={id:string;type:Kind;query:CanonicalQuery;fingerprint:string;data_revision:number;status:ReportStatus;
 evidence_count:number;captured_at:string;expires_at:string;projection:Projection;current_revision_changed:boolean};
export type ExportJob={id:string;snapshot_id:string;type:ReportKind;format:'csv'|'pdf';status:'queued'|'processing'|'ready'|'failed'|'expired';
 attempt:number;expected_data_revision:number;fingerprint:string;complete:boolean;query:CanonicalQuery;created_at:string;
 expires_at:string;ready_at:string|null;error_code:string|null;size_bytes:number|null;sha256:string|null;download_path:string|null};
export type ExportHistory={items:ExportJob[];next_cursor:string|null};
export type EvidenceSelector=Partial<Record<'period'|'bucket'|'account_id'|'currency'|'category_id'|'nature'|'kind'|'metric'|'aging_band'|'status'|'direction'|'transaction_id'|'obligation_id'|'type',string>>;
export type EvidenceRow={
 type:string;period?:string;position?:number;check?:AccountRow['check'];coverage_detail?:AccountRow['coverage_detail'];id?:string;opening_id?:string;check_id?:string;account_id?:string;transaction_id?:string;obligation_id?:string;
 currency?:string;native_currency?:string;obligation_currency?:string;effective_at?:string;source_id?:string;source_type?:string;provider_lineage?:import('./banking').Lineage;
 native_amount?:Amount;base_amount?:Amount;obligation_amount?:Amount;amount?:Amount;classification_revision?:number;
 components?:{id:string;component_no:number;kind:string;nature:string;native_amount:Amount;base_amount:Amount;category_id?:string|null;category_revision?:number|null;category_name?:string|null;loan_id?:string|null;metric_ids?:string[]}[];
 valuation?:{id:string;revision:number;rate:Amount;kind:string;business_date:string;policy:string;reason?:string|null};
 transfer?:{id:string;both_legs_in_scope:boolean;outgoing_id:string;incoming_id:string};refund?:{id:string;original_id:string;kind:string};
 import?:{batch_id:string;record_id:string;preview_id:string;mapping_id:string};issues?:string[];
 counterparty?:string;due_on?:string|null;status?:string;direction?:string;outstanding_amount?:Amount;total_amount?:Amount;
 settled_amount?:Amount;kind?:string;revision?:number;business_date?:string;effective_on?:string;settlement_id?:string|null;
 actual_rate?:Amount;obligation_per_native?:Amount;execution_kind?:string;execution_on?:string|null;valuation_revision?:number;event_id?:string;component_id?:string;valuation_id?:string;release_id?:string|null;aging_band?:string;reverses_id?:string|null;
};
export type EvidencePage={items:EvidenceRow[];total:number;evidence_count:number;next_cursor:string|null;fingerprint:string;data_revision:number};
export type Drill=(selector:EvidenceSelector,label:string)=>void;
