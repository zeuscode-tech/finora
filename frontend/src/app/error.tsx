'use client';
export default function ErrorBoundary({reset}:{error:Error;reset:()=>void}){return <div className="auth-wrap"><div className="card"><h1>Something went wrong</h1><p className="muted">Please retry. Your changes may not have been saved.</p><button className="btn btn-primary" onClick={reset}>Retry</button></div></div>}
