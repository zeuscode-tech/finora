import type {ExportJob,FrozenReport,ReportDocument,ReportKind} from './report-wire';
/** Current capture needs the reviewed token and exact query echo; a historical export uses the explicitly selected saved copy. */
export type Review={mode:'current';doc:ReportDocument}|{mode:'snapshot';snapshot:FrozenReport};
export function capturePayload(doc:ReportDocument){
 return {type:doc.report_type,query:doc.query,report_token:doc.report_token,expected_data_revision:doc.scope.data_revision,expected_fingerprint:doc.fingerprint};
}
export function exportPayload(review:Review,format:'csv'|'pdf',acknowledged:boolean){
 const doc=review.mode==='current'?review.doc:review.snapshot.projection;
 if(doc.report_type==='dashboard')throw Error('Select a financial report to export.');
 if(doc.status!=='complete'&&!acknowledged)throw Error('Acknowledge the incomplete report first.');
 const from=review.mode==='current'?capturePayload(review.doc):{
  type:review.snapshot.type,snapshot_id:review.snapshot.id,expected_data_revision:review.snapshot.data_revision,expected_fingerprint:review.snapshot.fingerprint,
 };
 return {...from,type:doc.report_type as ReportKind,format,acknowledge_incomplete:doc.status!=='complete'&&acknowledged};
}
export function retryEligible(job:ExportJob){
 return job.status==='failed'&&!!job.snapshot_id&&Date.parse(job.expires_at)>Date.now()&&['storage_unavailable','worker_interrupted'].includes(job.error_code||'');
}
