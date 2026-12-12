import {api} from './api';
export type Role='owner'|'editor'|'viewer';
export type Stock={amount:string;currency:string};
export type Account={id:string;name:string;type:'bank'|'cash'|'processor';currency:string;state:'active'|'archived';source_kind:'statement'|'manual';opening_on:string;opening_balance:Stock;observed_balance:(Stock&{as_of:string})|null;ledger_balance:null;reconciliation_status:'not_assessed';revision:number};
export type Observation=Stock&{id:string;account_id:string;as_of:string;source_kind:'manual'};
export type Currencies={code:string;minor_units:number}[];
export type List={items:Account[];meta:{next_cursor?:string;opening_totals:Stock[];currencies:Currencies}};
export type History={items:Observation[];meta:{next_cursor?:string}};
export function amountError(value:string,units:number,allowNegative:boolean){
  if(!/^-?\d{1,16}(?:\.\d{1,8})?$/.test(value))return 'Enter a plain decimal with up to 16 integer digits. Do not use commas or exponents.';
  if((value.split('.')[1]??'').length>units)return 'This currency accepts at most '+units+' fractional digits.';
  if(!allowNegative&&value.startsWith('-')&&!/^\-0(?:\.0+)?$/.test(value))return 'A cash balance cannot be negative.';
  return '';
}
export function sendFinancial<T>(path:string,body:unknown,method:'POST'|'PATCH',guard:string){
 return api<T>(path,{method,body:JSON.stringify(body),headers:method==='POST'?{'Idempotency-Key':guard}:{'If-Match':'"'+guard+'"'}});
}
export function localInputNow(){const now=new Date();return new Date(now.getTime()-now.getTimezoneOffset()*60000).toISOString().slice(0,16);}
