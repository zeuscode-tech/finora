import {nativeAmount} from './reconciliation';
import type {Amount, Flow, Projection, AccountRow} from './report-wire';
export const reportTitles = {'cash-flow':'Cash flow','operating-result':'Cash-basis operating result',obligations:'Obligations report',dashboard:'Overview'} as const;
export const reportMoney = (value:Amount|undefined,currency:string,minorUnits:number) => value == null ? '—' : nativeAmount(value,currency,minorUnits);
export const human = (value:string) => value.replaceAll('_',' ').replace(/^./,c=>c.toUpperCase());
export const scopeName=(kind:string)=>kind==='obligations'?'Organization-wide obligations':'Selected cash accounts';
export const scopesFor=(doc:Projection):[string,Flow][]=>doc.scope.display==='base_flow'?(doc.base_flow?[[doc.scope.base_currency,doc.base_flow]]:[]):Object.entries(doc.native);
const issueMap:Record<string,[string,string]>={
 PROVIDER_GAP:['Bank data does not establish complete coverage for this scope. Inspect fetch health and attest only independent evidence.','integrations'],
 PROVIDER_REVIEW_REQUIRED:['Bank evidence still needs a reviewed decision. Fetching it has not posted money.','integrations'],
 PROVIDER_CORRECTION_PENDING:['A bank correction is unresolved. Inspect the source before changing a posting.','integrations'],
 SOURCE_GAP:['Source coverage has gaps. Review the period and its evidence.','reconciliation'],
 OBSERVATION_MISSING:['No independent closing observation is recorded.','reconciliation'],
 REVIEW_REQUIRED:['The native balance needs review against its source.','reconciliation'],
 VARIANCE:['The observed closing differs from recorded cash.','reconciliation'],
 STALE_EVIDENCE:['The saved native reconciliation no longer describes current evidence.','reconciliation'],
 REPORT_EVIDENCE_CHANGED:['Reporting evidence changed since the saved check.','reconciliation'],
 FX_MISSING:['Historical valuation is missing. The base flow is a known subtotal.','exchange-rates'],
 UNSUPPORTED_VALUATION:['A posting cannot be valued under the frozen FX policy.','exchange-rates'],
 FX_EVIDENCE_CHANGED:['Frozen valuation evidence needs review.','exchange-rates'],
 TRANSFER_FX_UNAVAILABLE:['The base effect of a transfer is not known.','exchange-rates'],
 UNCLASSIFIED:['Some posted movements need a classification.','transactions'],
 TRANSFER_UNMATCHED:['A transfer lacks a verified matching leg.','transfers'],
 REFUND_UNRESOLVED:['A refund needs an eligible original allocation.','refunds'],
 LOAN_UNRESOLVED:['A principal allocation needs its loan evidence.','loans'],
 PAYOUT_UNRESOLVED:['A processor payout lacks a complete disposition.','transfers'],
 COMPENSATION_UNRESOLVED:['A dated compensation needs an explicit classification.','transactions'],
 UNSUPPORTED_CLASSIFICATION:['An allocation is not covered by this reporting policy.','transactions'],
 NO_APPLICABLE_ACCOUNT:['Selected accounts were not open in this period.','accounts'],
 ACCOUNT_SELECTION_REQUIRED:['More than 50 accounts exist. Select up to 50 under Report filters. No accounts have been silently omitted.','accounts'],
 NO_OBLIGATIONS:['No recorded obligations existed as of this date. The register is not proof that no other debts exist.','obligations'],
 NO_ACCOUNTS:['No financial accounts are in this workspace.','accounts'],
};
export function issueInfo(code:string,orgId:string):{label:string;href:string|null} {
 const entry=Object.hasOwn(issueMap,code)?issueMap[code]:undefined; return entry?{label:entry[0],href:'/o/'+encodeURIComponent(orgId)+'/'+entry[1]}:{label:'Additional evidence needs review.',href:null};
}
export function marginText(flow:Flow,status:string) {
 const p=flow.operating_known;
 if(status!=='complete'||!p.complete||p.revenue===null||p.revenue.startsWith('-')||!/[1-9]/.test(p.revenue)||p.margin_percent===null) return 'Not available';
 return p.margin_percent+'%';
}
export function agingLabel(band:string) {
 const bands:Record<string,string>={not_yet_due:'Not yet due',due_today:'Due today',days_1_30:'1–30 days overdue',days_31_60:'31–60 days overdue',
   days_61_90:'61–90 days overdue',days_91_plus:'91+ days overdue',unscheduled:'No due date'};
 return Object.hasOwn(bands,band)?bands[band]:human(band);
}

/** Opening is a contribution to the period's stock bridge, not a pre-opening balance observation. */
export function accountAvailability(row:Pick<AccountRow,'applicable_from'|'opened_during_period'>){
 if(row.applicable_from===null)return 'Not applicable: not yet open.';
 if(row.opened_during_period)return 'Opened within this period at '+row.applicable_from+'. Opening is the contribution at period start, not an observation before opening.';
 return null;
}
