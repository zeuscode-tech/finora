import Link from 'next/link';
export default function Page(){return <div className="auth-wrap"><main className="card auth-card"><h1>Password reset</h1><p>Your password has changed. Existing sessions were revoked.</p><Link className="btn btn-primary" href="/login">Log in</Link></main></div>}
