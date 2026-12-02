export interface DhcpLease {
  address?: string | null;
  mac_address?: string | null;
  host_name?: string | null;
  server?: string | null;
  status?: string | null;
  comment?: string | null;
  disabled?: boolean;
  dynamic?: boolean;
  last_seen?: string | null;
}

export interface ServerHost {
  id: string;
  name: string;
  address: string;
  kind: string;
  port: number | null;
  enabled: boolean;
}

export interface UptimeTarget {
  id: string;
  name: string;
  kind: string;
  target: string;
  port: number | null;
  enabled: boolean;
  effective_status: string;
  last_latency_ms: number | null;
}

export interface NetworkDevice {
  id: string;
  name: string;
  address: string | null;
  macAddress: string | null;
  leases: DhcpLease[];
  hosts: ServerHost[];
  uptimeTargets: UptimeTarget[];
  identities: string[];
  unknown: boolean;
}

interface NetworkEntry {
  sourceId: string;
  identities: string[];
  lease?: DhcpLease;
  host?: ServerHost;
  target?: UptimeTarget;
}

/** Нормализует IP, имя хоста, URL, адрес с портом или MAC для сопоставления. */
export function normalizeNetworkIdentity(value: string | null | undefined): string | null {
  const raw = value?.trim();
  if (!raw) return null;

  const mac = raw.replace(/[^a-f\d]/gi, "");
  if (/^[a-f\d]{12}$/i.test(mac) && /[:.-]/.test(raw)) {
    return `mac:${mac.toLowerCase()}`;
  }

  let candidate = raw;
  if (!/^[a-z][a-z\d+.-]*:\/\//i.test(candidate)) {
    const unwrapped = candidate.replace(/^\[|\]$/g, "");
    const isBareIpv6 = (unwrapped.match(/:/g)?.length ?? 0) > 1;
    candidate = isBareIpv6 ? `http://[${unwrapped}]` : `http://${candidate}`;
  }

  try {
    const hostname = new URL(candidate).hostname
      .replace(/^\[|\]$/g, "")
      .replace(/\.$/, "")
      .toLowerCase();
    return hostname || null;
  } catch {
    return null;
  }
}

function identities(...values: Array<string | null | undefined>): string[] {
  return [...new Set(values.map(normalizeNetworkIdentity).filter((value): value is string => Boolean(value)))];
}

/** Объединяет источники по общему IP, MAC или имени хоста. */
export function buildNetworkDevices(
  leases: DhcpLease[],
  hosts: ServerHost[],
  targets: UptimeTarget[],
): NetworkDevice[] {
  const entries: NetworkEntry[] = [
    ...leases.map((lease, index) => ({
      sourceId: `lease:${lease.address ?? lease.mac_address ?? index}`,
      identities: identities(lease.address, lease.mac_address, lease.host_name),
      lease,
    })),
    ...hosts.map((host) => ({
      sourceId: `host:${host.id}`,
      identities: identities(host.address, host.name),
      host,
    })),
    ...targets.map((target) => ({
      sourceId: `uptime:${target.id}`,
      identities: identities(target.target, target.name),
      target,
    })),
  ];

  const parents = entries.map((_, index) => index);
  const find = (value: number): number => {
    if (parents[value] !== value) parents[value] = find(parents[value]);
    return parents[value];
  };
  const join = (left: number, right: number) => {
    const leftRoot = find(left);
    const rightRoot = find(right);
    if (leftRoot !== rightRoot) parents[rightRoot] = leftRoot;
  };
  const firstOwner = new Map<string, number>();

  entries.forEach((entry, index) => {
    entry.identities.forEach((identity) => {
      const owner = firstOwner.get(identity);
      if (owner === undefined) firstOwner.set(identity, index);
      else join(index, owner);
    });
  });

  const groups = new Map<number, NetworkEntry[]>();
  entries.forEach((entry, index) => {
    const root = find(index);
    const group = groups.get(root) ?? [];
    group.push(entry);
    groups.set(root, group);
  });

  return [...groups.values()]
    .map((group) => {
      const groupLeases = group.flatMap((entry) => entry.lease ? [entry.lease] : []);
      const groupHosts = group.flatMap((entry) => entry.host ? [entry.host] : []);
      const groupTargets = group.flatMap((entry) => entry.target ? [entry.target] : []);
      const allIdentities = [...new Set(group.flatMap((entry) => entry.identities))].sort();
      const address = groupLeases.find((lease) => lease.address)?.address
        ?? groupHosts.find((host) => host.address)?.address
        ?? groupTargets.find((target) => target.target)?.target
        ?? null;
      const name = groupHosts.find((host) => host.name.trim())?.name.trim()
        ?? groupLeases.find((lease) => lease.host_name?.trim())?.host_name?.trim()
        ?? groupTargets.find((target) => target.name.trim())?.name.trim()
        ?? address
        ?? "Устройство";

      return {
        id: allIdentities[0] ? `device:${allIdentities[0]}` : group[0].sourceId,
        name,
        address,
        macAddress: groupLeases.find((lease) => lease.mac_address)?.mac_address ?? null,
        leases: groupLeases,
        hosts: groupHosts,
        uptimeTargets: groupTargets,
        identities: allIdentities,
        unknown: groupLeases.length > 0 && groupHosts.length === 0,
      };
    })
    .sort((left, right) => left.name.localeCompare(right.name, "ru"));
}
