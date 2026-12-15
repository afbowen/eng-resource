import { useEffect, useRef, useState, type ReactNode } from 'react';
import { createRoot } from 'react-dom/client';
import {
  Activity, ArrowUpRight, Cable, ChevronDown, CircleHelp, ClipboardList,
  Clock3, Cpu, Database, HardDrive, LayoutGrid, ListChecks, ScanLine,
  Server, Terminal, X,
} from 'lucide-react';
import { api, ApiError, type Diagnostic, type Host, type Job, type JobDetails, type Resource, type Snapshot } from './api';
import './style.css';

const sections = {
  overview: { title: 'Overview', icon: LayoutGrid, subtitle: 'Connectivity and activity across enrolled computers.' },
  resources: { title: 'Resources', icon: Cpu, subtitle: 'Inspect inventory and reservations by computer.' },
  jobs: { title: 'Jobs', icon: Terminal, subtitle: 'Follow current and recent jobs visible to the selected project.' },
  audit: { title: 'Audit', icon: ClipboardList, subtitle: 'Review recent decisions and state changes by computer.' },
};
type Section = keyof typeof sections;
type Selection = { kind: 'resource' | 'job'; host: string; id: string };

function currentSection(): Section {
  const hash = location.hash.slice(1);
  return Object.hasOwn(sections, hash) ? hash as Section : 'overview';
}

const names: Record<string, string> = {
  usb: 'USB', serial: 'Serial', can: 'CAN', test_dataset: 'Dataset',
  development_directory: 'Development directory', synthetic_python: 'Synthetic Python',
  operator_reported: 'Operator reported', recovery_required: 'Recovery required',
};
const words = (value: string) => names[value] ?? value.replaceAll('_', ' ');
const date = (value: string | null) => value ? new Date(value).toLocaleString(undefined, {
  month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit', second: '2-digit',
}) : '—';
const shortId = (id: string) => id.slice(0, 8);
const displayName = (host: Host) => host.transport === 'unix' ? host.host?.name ?? 'Local computer' : host.label;
const simulated = (resource: Resource) => resource.kind === 'simulated' || resource.observation_source === 'simulated';
const currentJob = (job: Job) => ['starting', 'running'].includes(job.state);

function Badge({ state }: { state: string }) {
  return <span className={`badge state-${state.replace(/[^a-z_]/g, '')}`}><i aria-hidden="true" />{words(state)}</span>;
}

function resourceState(host: Host, resource: Resource) {
  if (host.connectivity !== 'online') return 'unknown';
  if (resource.availability === 'quarantined') return 'quarantined';
  if (resource.administrative_state === 'enabled' && resource.presence === 'unknown') return 'unknown';
  if (resource.presence === 'absent') return 'offline';
  return resource.availability;
}

function DiagnosticLine({ error }: { error: Diagnostic | null }) {
  return error && <p className="notice"><CircleHelp size={16} aria-hidden="true" />{error.message}</p>;
}

function Resources({ host, select }: { host: Host; select: (selection: Selection) => void }) {
  if (host.resource_error) return <DiagnosticLine error={host.resource_error} />;
  if (!host.resources.length) return <p className="empty">
    {host.connectivity === 'online' ? 'No resources are visible to this project identity.' : 'Resource availability is unknown.'}
  </p>;
  return <div className="rows">{host.resources.map(resource => {
    const Icon = simulated(resource) ? ScanLine : resource.kind === 'test_dataset' ? Database : HardDrive;
    return <button type="button" className="record" key={resource.resource_id}
      onClick={() => select({ kind: 'resource', host: host.label, id: resource.resource_id })}>
      <span className={`record-icon${simulated(resource) ? ' simulated' : ''}`}><Icon size={18} aria-hidden="true" /></span>
      <span className="record-name"><strong>{resource.name}</strong><small>
        {simulated(resource) ? 'Simulated' : words(resource.kind)}
        {resource.capabilities.length > 0 && ` · ${resource.capabilities.map(cap => cap.name).join(', ')}`}
      </small></span>
      {resource.holds.length > 0 && <span className="record-meta">{resource.holds.length} visible {resource.holds.length === 1 ? 'hold' : 'holds'}</span>}
      <Badge state={resourceState(host, resource)} />
      <ArrowUpRight className="record-arrow" size={16} aria-hidden="true" />
    </button>;
  })}</div>;
}

function AuditNotice({ host }: { host: Host }) {
  if (host.audit_error) return <DiagnosticLine error={host.audit_error} />;
  if (host.audit_syncing) return <p className="notice"><Clock3 size={16} aria-hidden="true" />Reading project audit history. Newer events will appear as it catches up.</p>;
  return null;
}

function Jobs({ host, select, overview = false }: { host: Host; select: (selection: Selection) => void; overview?: boolean }) {
  const jobs = [...host.jobs].sort((left, right) => Number(currentJob(right)) - Number(currentJob(left)));
  const visible = overview ? jobs.slice(0, Math.max(3, jobs.filter(currentJob).length)) : jobs;
  return <>
    <AuditNotice host={host} />
    {!visible.length && !host.audit_error && <p className="empty">
      {host.connectivity === 'online' ? 'No jobs have appeared in the visible project audit.' : 'Job activity is unknown.'}
    </p>}
    {visible.length > 0 && <div className="rows">{visible.map(job =>
      <button type="button" className="record" key={job.job_id}
        onClick={() => select({ kind: 'job', host: host.label, id: job.job_id })}>
        <span className="record-icon"><Terminal size={18} aria-hidden="true" /></span>
        <span className="record-name"><strong>Job <code>{shortId(job.job_id)}</code></strong><small>{job.project ?? 'Project unknown'}</small></span>
        <span className="record-meta">{date(job.updated_at)}</span>
        <Badge state={host.connectivity === 'online' && !host.audit_error && !host.audit_syncing ? job.state : 'unknown'} />
        <ArrowUpRight className="record-arrow" size={16} aria-hidden="true" />
      </button>
    )}</div>}
  </>;
}

function Audit({ host }: { host: Host }) {
  return <>
    <AuditNotice host={host} />
    {!host.events.length && !host.audit_error && <p className="empty">No project activity to show.</p>}
    {host.events.length > 0 && <ol className="events">{host.events.map(event =>
      <li key={event.event_id}>
        <span className="record-icon"><ListChecks size={16} aria-hidden="true" /></span>
        <span className="record-name"><strong>{event.action}</strong>
          <small>{words(event.reason)}{typeof event.details.job_id === 'string' && ` · Job ${shortId(event.details.job_id)}`}</small></span>
        <time dateTime={event.time}>{date(event.time)}</time>
        <Badge state={event.outcome} />
      </li>
    )}</ol>}
  </>;
}

function Computer({ host, section, expanded, toggle, select }: {
  host: Host; section: Section; expanded: boolean; toggle: () => void;
  select: (selection: Selection) => void;
}) {
  const name = displayName(host);
  const overview = section === 'overview';
  const title = <><span className="computer-icon"><Server size={23} aria-hidden="true" /></span>
    <span className="computer-name"><strong>{name}</strong><small>
      {host.transport === 'ssh' ? 'Enrolled SSH' : 'Local Unix'}
      {host.host?.name && host.host.name !== name && ` · ${host.host.name}`}
      {host.host?.project && ` · ${host.host.project}`}
    </small></span>
    <Badge state={host.connectivity} /></>;
  return <article className="computer">
    {overview ? <h3><button type="button" className="computer-title" aria-expanded={expanded} onClick={toggle}>
      {title}<ChevronDown className={expanded ? 'chevron open' : 'chevron'} size={18} aria-hidden="true" />
    </button></h3> : <h2 className="computer-title">{title}</h2>}
    {expanded && <div className="computer-body">
      <DiagnosticLine error={host.connection_error} />
      {host.connectivity !== 'online' && host.last_seen && <p className="stale">Last reached {date(host.last_seen)}. Showing last recorded details.</p>}
      {(overview || section === 'resources') && <section className="computer-section">
        {overview && <h4>Resources</h4>}<Resources host={host} select={select} />
      </section>}
      {(overview || section === 'jobs') && <section className="computer-section">
        {overview && <h4>Jobs</h4>}<Jobs host={host} select={select} overview={overview} />
      </section>}
      {section === 'audit' && <section className="computer-section"><Audit host={host} /></section>}
    </div>}
  </article>;
}

function Fields({ fields }: { fields: [string, ReactNode][] }) {
  return <dl className="fields">{fields.map(([label, value]) =>
    <div key={label}><dt>{label}</dt><dd>{value ?? '—'}</dd></div>)}</dl>;
}

function ResourceDetails({ host, resource }: { host: Host; resource: Resource }) {
  return <>
    <div className="detail-status"><Badge state={resourceState(host, resource)} />
      {simulated(resource) && <span className="simulated-label"><ScanLine size={16} aria-hidden="true" />Simulated inventory</span>}</div>
    <Fields fields={[
      ['Kind', words(resource.kind)], ['Steward', resource.steward],
      ['Resource ID', <code>{resource.resource_id}</code>],
      ['Administrative state', words(resource.administrative_state)], ['Presence', words(resource.presence)],
      ['Operational state', words(resource.operational_state)], ['Observation', words(resource.observation_source)],
      ['Observed at', date(resource.observed_at)], ['Binding generation', resource.binding_generation],
      ['Enforcement', words(resource.enforcement)],
    ]} />
    <h3>Capabilities</h3>
    {resource.capabilities.length ? <ul className="capabilities">{resource.capabilities.map(cap =>
      <li key={cap.name}><strong>{cap.name}</strong><span>{cap.intents.map(words).join(', ')} · {cap.modes.join(', ')} · share limit {cap.share_limit}</span></li>
    )}</ul> : <p className="empty">No capabilities reported.</p>}
    <h3>Reservation holds</h3>
    {resource.holds.length ? <ul className="hold-list">{resource.holds.map(id => <li key={id}><code>{id}</code></li>)}</ul> :
      <p className="empty">No reservation hold IDs are visible to this identity.</p>}
  </>;
}

function JobDetail({ host, job }: { host: Host; job: Job }) {
  const [details, setDetails] = useState<JobDetails | null>(null);
  const [note, setNote] = useState('');
  const online = host.connectivity === 'online';
  const activitiesCurrent = online && !host.audit_error && !host.audit_syncing;
  useEffect(() => {
    if (!online) return;
    const controller = new AbortController();
    api<JobDetails>(`job?${new URLSearchParams({ host: host.label, id: job.job_id })}`, controller.signal)
      .then(value => { setDetails(value); setNote(''); })
      .catch(error => {
        if (controller.signal.aborted) return;
        setDetails(null);
        setNote(error instanceof ApiError && error.code === 'JOB_NOT_FOUND'
          ? 'Showing project audit. Full job status is scoped to the submitting identity.'
          : 'Job status could not be read. Showing the latest visible audit event.');
      });
    return () => controller.abort();
  }, [online, host.label, job.job_id, job.updated_at, job.state]);
  const visible = online ? details : null;
  return <>
    <div className="detail-status"><Badge state={visible?.state ?? (activitiesCurrent ? job.state : 'unknown')} />
      <span className="muted">{visible ? 'Confirmed by daemon' : 'Project audit'}</span></div>
    {note && <p className="notice">{note}</p>}
    <Fields fields={[
      ['Job ID', <code>{job.job_id}</code>], ['Project', job.project],
      ['Submitting principal', job.principal_id ? <code>{job.principal_id}</code> : null],
      ['Lease ID', (visible?.lease_id ?? job.lease_id) ? <code>{visible?.lease_id ?? job.lease_id}</code> : null],
      ['Last audit update', date(job.updated_at)], ['Outcome', visible?.result?.outcome ?? job.outcome],
      ...(visible ? [
        ['Source SHA-256', <code>{visible.source_sha256}</code>],
        ['Exit status', visible.result?.exit_status ?? null],
        ['Elapsed time', visible.result ? `${visible.result.elapsed_ms} ms` : null],
      ] as [string, ReactNode][] : []),
    ]} />
  </>;
}

function Details({ selection, host, close }: { selection: Selection; host: Host | undefined; close: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => { dialog.current?.showModal(); }, []);
  const resource = selection.kind === 'resource' ? host?.resources.find(item => item.resource_id === selection.id) : undefined;
  const job = selection.kind === 'job' ? host?.jobs.find(item => item.job_id === selection.id) : undefined;
  return <dialog ref={dialog} aria-labelledby="detail-title" onClose={close}>
    <header className="detail-heading"><div>
      <p>{host ? displayName(host) : selection.host}</p>
      <h2 id="detail-title">{resource?.name ?? (job ? `Job ${shortId(job.job_id)}` : 'Details')}</h2>
    </div><button type="button" className="icon-button" aria-label="Close details" onClick={() => dialog.current?.close()}><X size={21} /></button></header>
    <div className="detail-body">
      {host && resource && <ResourceDetails host={host} resource={resource} />}
      {host && job && <JobDetail key={job.job_id} host={host} job={job} />}
      {!resource && !job && <p className="empty">This record is no longer visible.</p>}
    </div>
  </dialog>;
}

function Metrics({ hosts }: { hosts: Host[] }) {
  const online = hosts.filter(host => host.connectivity === 'online');
  const inventoryHosts = online.filter(host => !host.resource_error);
  const auditHosts = online.filter(host => !host.audit_error && !host.audit_syncing);
  const resources = inventoryHosts.flatMap(host => host.resources.map(resource => resourceState(host, resource)));
  const jobs = auditHosts.flatMap(host => host.jobs);
  return <div className="metrics" aria-label="Overview counts">
    <div><span className="metric-icon"><Server size={18} /></span><span>Computers online<strong>{online.length}<small> / {hosts.length}</small></strong></span></div>
    <div><span className="metric-icon"><Cpu size={18} /></span><span>Available resources<strong>{inventoryHosts.length ? resources.filter(state => state === 'available').length : '—'}</strong></span></div>
    <div><span className="metric-icon"><Cable size={18} /></span><span>Reserved resources<strong>{inventoryHosts.length ? resources.filter(state => state === 'reserved').length : '—'}</strong></span></div>
    <div><span className="metric-icon"><Terminal size={18} /></span><span>Current jobs<strong>{auditHosts.length ? jobs.filter(currentJob).length : '—'}</strong></span></div>
  </div>;
}

function App() {
  const [section, setSection] = useState(currentSection);
  const [snapshot, setSnapshot] = useState<Snapshot | null>(null);
  const [problem, setProblem] = useState('');
  const [expanded, setExpanded] = useState<Record<string, boolean>>({});
  const [selection, setSelection] = useState<Selection | null>(null);
  useEffect(() => {
    const navigate = () => setSection(currentSection());
    window.addEventListener('hashchange', navigate);
    return () => window.removeEventListener('hashchange', navigate);
  }, []);
  useEffect(() => {
    const controller = new AbortController();
    let timer: number;
    async function refresh() {
      try {
        const value = await api<Snapshot>('snapshot', controller.signal);
        setSnapshot(value);
        setProblem('');
      } catch (error) {
        if (!controller.signal.aborted) {
          setSnapshot(null);
          setProblem(error instanceof ApiError ? error.message : 'The local UI server could not be reached. Reconnecting…');
        }
      }
      if (!controller.signal.aborted) timer = window.setTimeout(refresh, 2000);
    }
    void refresh();
    return () => { controller.abort(); clearTimeout(timer); };
  }, []);
  const hosts = snapshot?.hosts ?? [];
  const defaultOpen = hosts[0]?.label;
  return <div className="shell">
    <aside className="sidebar">
      <a href="#overview" className="brand"><span className="mark"><Activity size={24} /></span><span>Engineering <br />Resource</span></a>
      <nav aria-label="Main navigation">
        {(Object.keys(sections) as Section[]).map(key => {
          const { icon: Icon, title } = sections[key];
          return <a key={key} href={`#${key}`} aria-current={section === key ? 'page' : undefined}>
            <Icon size={19} aria-hidden="true" />{title}
          </a>;
        })}
      </nav>
      <div className="sidebar-footer"><span className="footer-icon"><Cable size={16} aria-hidden="true" /></span><span>{location.protocol === 'https:' ? <a href="/auth/logout">Sign out</a> : 'Local session'}<small>Read-only inspection</small></span></div>
    </aside>
    <div className="workspace">
      <header className="topbar"><span><LayoutGrid size={17} aria-hidden="true" /> Workspace <span className="slash">/</span> <strong>{sections[section].title}</strong></span>
        <span className="refresh"><span className={problem ? 'refresh-dot interrupted' : 'refresh-dot'} />
          {problem ? 'Connection interrupted' : 'Auto-refresh on'}</span>
      </header>
      <main id="main">
        <div className="page-heading"><h1>{section === 'overview' ? 'Computer overview' : sections[section].title}</h1><p>{sections[section].subtitle}</p></div>
        {problem && <p className="notice connection" role="status">{problem}</p>}
        {!problem && !snapshot && <p className="notice connection" role="status">Connecting to the local UI server…</p>}
        {section === 'overview' && snapshot && <Metrics hosts={hosts} />}
        {section === 'overview' && snapshot && <div className="list-heading"><h2>Computers</h2><span>{hosts.length} configured</span></div>}
        <div className="computer-list">
          {hosts.map(host => {
            const open = expanded[host.label] ?? host.label === defaultOpen;
            return <Computer host={host} key={host.label} section={section} expanded={section !== 'overview' || open}
              toggle={() => setExpanded(previous => ({ ...previous, [host.label]: !open }))} select={setSelection} />;
          })}
        </div>
      </main>
    </div>
    {selection && <Details selection={selection} host={hosts.find(host => host.label === selection.host)} close={() => setSelection(null)} />}
  </div>;
}

createRoot(document.getElementById('root')!).render(<App />);
