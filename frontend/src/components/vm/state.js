// What the VM window and its dialogs share (was five module variables of vm-manager.js; ARC-5).
export const vmState = {
  window: null, // was the module variable vmWindow
  list: [], // was the module variable vmList
  telemetry: null, // was the module variable vmTelemetry
  isos: [], // was the module variable vmIsos
  diskImages: [], // ready-made disks such as Home Assistant OS (VMs decision 5)
  /** @type {any[] | null} */
  bridges: [], // was the module variable vmBridges; none until the host says (never a made-up br0)
  networks: [], // GET /api/vms/networks: [{id: 'nat'}, {id: 'br0', kind: 'home'}] (VM rebuild)
  /** @type {null | (() => Promise<unknown>)} reads the list again and redraws; set by the window */
  reload: null,
  /** @type {null | (() => Promise<void>)} refresh even when only a console is visible */
  refreshLight: null,
  /** @type {null | ((vmId: string, act: string) => unknown)} runs a tile's or page's action; set by the window */
  act: null,
  /** @type {null | ((vmId: string, section?: string) => unknown)} opens a machine's page; set by the window */
  openPage: null,
  /** @type {null | { last: Map<string, number>, covered: Set<string>, count: Map<string, number> }} each machine's newest backup (library.js backupFacts) */
  backups: null,
  homeForNew: false, // the household gives new machines the home network (Virtual Machines settings)
  /** @type {null | { pool: string, free: number }} where new machines are made and its free space (create-picker.js) */
  newPlace: null,
  /** @type {null | { here: boolean, on: boolean }} light machines (LXC): Kiboto OS has them, and they are turned on (lxc-cards.js) */
  lxc: null,
  /** @type {string[]} the light machines' names, so a new one gets a free name */
  lxcNames: [],
  /** @type {any[]} Visible light machines only. Keep them out of VM-specific actions and backups. */
  lightMachines: [],
  loaded: false, // the first read of the list has answered (the library shows tiles, not placeholders)
};

/** The fields the light list carries (backend/services/vm_view.py: _LIGHT_KEYS, then ip, network,
 *  stats, pending, viewers and held): one it leaves out is no longer true, the rest of the record stays. */
export const LIGHT_FIELDS = [
  'id',
  'name',
  'state',
  'os_family',
  'acceleration',
  'uptime_seconds',
  'shutdown_waited_seconds',
  'turn_off_offered',
  'paused_at',
  'save_failed',
  'moved_from',
  'compact_kept',
  'reclaim',
  'last_on_at',
  'restarting',
  'restart_how',
  'restart_late',
  'ip',
  'ip_address',
  'network',
  'stats',
  'held',
  'pending',
  'viewers',
];

/**
 * Lays the light list (state, address, network, numbers) over the full records kept, by id. The
 * light reply carries only those fields: it used to replace the list, and the cards lost their
 * description, size and devices, and Settings opened from such a record saved its devices away.
 * A machine not seen before, or whose state changed (its error, boot and guest tools with it), is
 * listed in `fresh`, to be read in full; a machine gone from the reply is dropped.
 * @param {any[]} kept
 * @param {any[]} light
 * @returns {{ list: any[], fresh: string[] }}
 */
export function mergeLight(kept, light) {
  const byId = new Map((kept || []).map((v) => [v.id, v]));
  const fresh = [];
  const list = light
    .filter((v) => v && v.id)
    .map((v) => {
      const had = byId.get(v.id);
      if (!had || had.state !== v.state) fresh.push(v.id);
      if (!had) return v;
      for (const k of LIGHT_FIELDS) if (!(k in v)) delete had[k]; // the server left it out: gone
      return Object.assign(had, v);
    });
  return { list, fresh };
}

/** Puts a machine's full record (GET /api/vms/{id}) in the list in place of the one kept (the same
 *  object, so the dialogs holding it see the new one; no field of the old one is left behind). */
export function keepFull(vm) {
  if (!vm || !vm.id) return null;
  const had = vmState.list.find((v) => v.id === vm.id);
  if (had) {
    for (const k of Object.keys(had)) delete had[k];
    return Object.assign(had, vm);
  }
  vmState.list.push(vm);
  return vm;
}
