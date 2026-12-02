/**
 * UI-49: every query key carries tenant, principal and scope. A key never holds a token or a sensitive value.
 */
export interface Scope {
  tenantId: string;
  principalId: string;
}

export function scopedKey(scope: Scope, ...rest: readonly unknown[]): readonly unknown[] {
  if (!scope.tenantId || !scope.principalId) throw new Error("query key requires tenant and principal");
  return ["tenant", scope.tenantId, "principal", scope.principalId, ...rest];
}
