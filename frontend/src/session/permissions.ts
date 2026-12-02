/** Permission check against the permissions list of GET /v1/me. Unknown means denied. */
export function makeCan(permissions: readonly string[] | undefined): (permission: string) => boolean {
  const set = new Set(permissions ?? []);
  return (permission) => set.has(permission);
}
