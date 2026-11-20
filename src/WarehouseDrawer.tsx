import React,{useEffect,useRef} from 'react';

export default function WarehouseDrawer({title,onClose,children,returnFocus}:{title:string;onClose:()=>void;children:React.ReactNode;returnFocus:HTMLElement|null}){
 const panel=useRef<HTMLElement>(null),close=useRef(onClose);close.current=onClose;
 useEffect(()=>{
  const el=panel.current!,previous=returnFocus||document.activeElement as HTMLElement;
  (el.querySelector('button')||el).focus();
  const key=(e:KeyboardEvent)=>{if(e.key==='Escape'){e.preventDefault();e.stopImmediatePropagation();close.current()}};
  document.addEventListener('keydown',key,true);
  return()=>{document.removeEventListener('keydown',key,true);if(previous?.isConnected)previous.focus()};
 },[]);
 return <aside ref={panel} className="warehouse-drawer" role="dialog" aria-label={title} tabIndex={-1}><header className="warehouse-drawer-heading"><h2>{title}</h2><button aria-label="关闭侧栏" onClick={onClose}>×</button></header><div className="warehouse-drawer-content">{children}</div></aside>;
}
