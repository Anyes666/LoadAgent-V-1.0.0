const icons={
  cube:'M12 2 2.8 7.2v9.6L12 22l9.2-5.2V7.2L12 2ZM3 7.3l9 5.2 9-5.2M12 12.5V22M7.5 4.6l9.1 5.1',
  layers:'m12 3 10 5-10 5L2 8l10-5ZM2 12l10 5 10-5M2 16l10 5 10-5',
  list:'M5 3h14a1 1 0 0 1 1 1v16a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1ZM8 8h8M8 12h8M8 16h5',
  check:'m5 12 4.5 4.5L19 7', shield:'m12 2 8 3v6c0 5-2.6 8.1-8 11-5.4-2.9-8-6-8-11V5Zm-4 9 3 3 5-5',
  download:'M12 2v13m-5-5 5 5 5-5M4 15v5h16v-5',
  upload:'M12 16V3m-5 5 5-5 5 5M4 15v5h16v-5',
  clock:'M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18Zm0 4v6l4 2',
  play:'M6 4v16l14-8L6 4Z',pause:'M7 4h3v16H7ZM14 4h3v16h-3Z',
  prior:'M5 5v14M19 5 8 12l11 7Z',next:'M19 5v14M5 5l11 7-11 7Z',
  undo:'M3 4v6h6M3.5 10a8.5 8.5 0 1 1 1.1 7',
  fit:'M3 9V4h5m8 0h5v5M3 15v5h5m8 0h5v-5',plus:'M5 12h14M12 5v14',
  minus:'M5 12h14',right:'m9 6 6 6-6 6',left:'m15 6-6 6 6 6',down:'m6 9 6 6 6-6',
  focus:'M12 2v4m0 12v4M2 12h4m12 0h4M12 5a7 7 0 1 1 0 14 7 7 0 0 1 0-14Zm0 5a2 2 0 1 0 0 4 2 2 0 1 0 0-4Z',
  route:'M6 5h10a3.5 3.5 0 1 1 0 7H8a3.5 3.5 0 1 0 0 7h10M3 5a2 2 0 1 0 4 0 2 2 0 1 0-4 0Zm14 14a2 2 0 1 0 4 0 2 2 0 1 0-4 0Z',
  tag:'M3 3h9l9 9-9 9-9-9V3Zm6 5a1 1 0 1 0-2 0 1 1 0 0 0 2 0Z',
  truck:'M2 17V5h13v12m0-9h4l3 4v5h-2M9 17h7M2 17h3m4 1a2 2 0 1 0-4 0 2 2 0 1 0 4 0Zm11 0a2 2 0 1 0-4 0 2 2 0 1 0 4 0Z',
  info:'M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18ZM12 11v6M12 7v.5',
  image:'M3 7h4l2-3h6l2 3h4v13H3V7Zm9 2a4 4 0 1 0 0 8 4 4 0 0 0 0-8Z',
  x:'M5 5l14 14M19 5 5 19',alarm:'m12 3 10 17H2L12 3Zm0 6v5m0 3v.15',
  expand:'M3 9V3h6m6 0h6v6M3 15v6h6m6 0h6v-6M3 3l6 6m6 6 6 6',
  compass:'m5 19 4-10 10-4-4 10-10 4ZM9 9l6 6',
  menu:'M3 6h18M3 12h18M3 18h18',
  chart:'M4 20h16M6 16V9m6 7V4m6 12v-5',
}
export type Glyph=keyof typeof icons
export function Icon({name,size=18}:{name:Glyph;size?:number}) {
  const filled=name==='pause'||name==='play'
  return <svg width={size} height={size} viewBox="0 0 24 24" aria-hidden="true" fill={filled?'currentColor':'none'}
    stroke="currentColor" strokeWidth={filled?1:1.75} strokeLinecap="round" strokeLinejoin="round"><path d={icons[name]}/></svg>
}
export function Brand() {
  return <div className="brand"><svg viewBox="0 0 44 44" width="36" height="36" aria-hidden="true">
    <path fill="#129a88" d="M22 1 42 12 22 23 2 12Z"/>
    <path fill="#ade3d7" d="M21 2 25 4 7 15 3 13Z"/>
    <path fill="#00766e" d="M2 15 20.5 25.3V43L2 32Z"/>
    <path fill="#123e50" d="M42 15 23.5 25.3V43L42 32Z"/>
    <path fill="#fff" d="m7 22 4 2.2v5l6 3.5v4.5L7 31.5Z"/>
  </svg><b>Load<span>Agent</span></b></div>
}
