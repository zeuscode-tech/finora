import Link from 'next/link';
import { lineageHref } from '@/lib/banking';
export function ProviderSourceLink({
  org,
  lineage,
}: {
  org: string;
  lineage: unknown;
}) {
  const link = lineageHref(org, lineage);
  return link ? <Link href={link}>Bank source evidence</Link> : null;
}
