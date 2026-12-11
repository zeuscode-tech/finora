import Link from 'next/link';
export default function Page(){return <div className="auth-wrap"><main className="card auth-card"><h1>Session expired</h1><p>Log in again to continue.</p><Link className="btn btn-primary" href="/login">Log in</Link></main></div>}
