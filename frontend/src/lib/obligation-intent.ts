/** Save only the operation fingerprint and UUID in this browser; no customer names, raw bodies, rates or balances.
 * After ambiguous transport failure, re-entering exactly the same review reuses the key, including after a tab closes or reloads.
 * Actor / organization / endpoint / revision are included. Success forgets it, permitting an intentional new identical record.
 */
type Bucket = Pick<Storage, 'getItem' | 'setItem' | 'removeItem'>;
export async function operationKey(
  storage: Bucket,
  actor: string,
  operation: {
    url: string;
    method: string;
    revision?: number;
    body: Record<string, unknown>;
  },
) {
  const value = JSON.stringify([
    actor,
    operation.url,
    operation.method,
    operation.revision ?? null,
    operation.body,
  ]);
  const bytes = await crypto.subtle.digest(
    'SHA-256',
    new TextEncoder().encode(value),
  );
  const slot =
    'finora.obligations.intent.v1.' +
    Array.from(new Uint8Array(bytes), (n) =>
      n.toString(16).padStart(2, '0'),
    ).join('');
  const claim = () => {
    const previous = storage.getItem(slot);
    const key =
      previous && /^[a-f0-9-]{36}$/.test(previous)
        ? previous
        : crypto.randomUUID();
    if (previous !== key) storage.setItem(slot, key);
    return {
      key,
      clear: () => {
        if (storage.getItem(slot) === key) storage.removeItem(slot);
      },
    };
  };
  // Independent tabs confirming the same still-pending decision should share one key.
  const locks = globalThis.navigator?.locks;
  return locks ? locks.request(slot, claim) : claim();
}
