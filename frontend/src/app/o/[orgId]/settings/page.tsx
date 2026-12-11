import {SettingsPage} from '@/components/org-views';
import {OwnerOnly} from '@/components/owner-only';
export default function Page(){return <OwnerOnly><SettingsPage/></OwnerOnly>}
