/** Only the visual coordinate may become a JS Number; authoritative labels remain exact. */
export function chartUnits(value:string|null,units:number):number|null|'unsafe'{
 if(value===null)return null;
 if(!/^-?\d+(\.\d+)?$/.test(value)||!Number.isInteger(units)||units<0||units>8)return 'unsafe';
 const [whole,fraction='']=value.replace(/^-/,'').split('.');
 if(/[1-9]/.test(fraction.slice(units))||whole.length>16)return 'unsafe';
 const magnitude=BigInt(whole+fraction.slice(0,units).padEnd(units,'0'));
 if(magnitude>BigInt(Number.MAX_SAFE_INTEGER))return 'unsafe';
 return Number(value.startsWith('-')?-magnitude:magnitude);
}
