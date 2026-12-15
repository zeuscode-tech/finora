import type {EvidenceRow,EvidenceSelector} from './report-wire';

type Component=NonNullable<EvidenceRow['components']>[number];
/** A captured posting remains whole. Label the matching allocation(s) without hiding sibling context or inventing amounts. */
export function allocationMatch(part:Component,selection:EvidenceSelector):'match'|'context'|'posting'{
 const {category_id,kind,nature,metric}=selection;
 const metricIsPerPosting=!metric||['opening','stock_entered','closing','net','gross_inflows','gross_outflows','valuation'].includes(metric);
 if(!category_id&&!kind&&!nature&&metricIsPerPosting)return 'posting';
 const matches=(!category_id||category_id===(part.category_id??'uncategorized'))&&(!kind||kind===part.kind)&&(!nature||nature===part.nature)
  &&(metricIsPerPosting||part.metric_ids?.includes(metric!));
 return matches?'match':'context';
}
