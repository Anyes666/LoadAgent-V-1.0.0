import * as T from 'three';
import {AssetPool,AssetScope,kit} from './resources';
export function createAMR(id:string,pool:AssetPool){
 const scope=new AssetScope(pool),k=kit(scope),root=k.group(null,id),{put,box,rounded,cyl,M,wheel}=k;
 put(root,rounded(.95,.16,.65,.05),M.dark,0,.09,0);put(root,rounded(.93,.13,.63,.04),M.white,0,.17,0);
 for(const z of [-.215,.215])wheel(root,0,.078,z,.078,.052);
 for(const x of [-.36,.36])for(const z of [-.245,.245]){const c=put(root,cyl(.042,.026,12),M.rubber,x,.048,z);c.rotation.x=Math.PI/2}
 put(root,rounded(.72,.035,.54,.025),M.steel,0,.256,0);
 for(const z of [-.30,.30]){put(root,cyl(.05,.018),M.dark,0,.25,z);put(root,cyl(.047,.025),M.glass,0,.276,z);put(root,cyl(.048,.009),M.black,0,.29,z)}
 for(const x of [-.478,.478])put(root,box(.025,.08,.55),M.black,x,.11,0);
 put(root,box(.54,.008,.06),M.yellow,0,.28,0);
 return {root,dispose(){root.removeFromParent();root.clear();scope.dispose()}};
}
export function createPalletJack(id:string,pool:AssetPool){
 const scope=new AssetScope(pool),k=kit(scope),root=k.group(null,id),{put,box,rounded,cyl,M,wheel}=k;
 put(root,rounded(.62,.62,.52,.05),M.yellow,0,.46,-.42);put(root,rounded(.58,.28,.44,.035),M.dark,0,.82,-.42);
 wheel(root,0,.20,-.48,.2,.12);
 for(const x of [-.26,.26]){put(root,box(.16,.055,1.15),M.steel,x,.085,.62);const c=put(root,cyl(.065,.045),M.rubber,x,.065,.78);c.rotation.x=Math.PI/2}
 const handle=k.group(root,'handle');handle.position.set(0,.86,-.68);put(handle,cyl(.026,.95),M.frame,0,.44,0).rotation.x=-.22;put(handle,box(.30,.055,.055),M.black,0,.92,-.1);
 for(const x of [-.12,.12])put(handle,box(.055,.05,.14),M.black,x,.92,-.1);
 return {root,dispose(){root.removeFromParent();root.clear();scope.dispose()}};
}
export function createCarrier(id:string,pool:AssetPool){
 const scope=new AssetScope(pool),k=kit(scope),root=k.group(null,id),{put,box,M}=k;
 // Static V2-A carrier. Under-frame clearance .36m; lift/transfer validation belongs to V2-B.
 for(const x of [-.62,.62])for(const z of [-.46,.46])put(root,box(.075,.48,.075),M.frame,x,.24,z);
 for(const z of [-.50,.50])put(root,box(1.32,.08,.08),M.yellow,0,.40,z);
 for(const x of [-.62,.62])put(root,box(.08,.08,1.08),M.yellow,x,.40,0);
 put(root,box(1.15,.045,.9),M.steel,0,.4625,0);
 return {root,dispose(){root.removeFromParent();root.clear();scope.dispose()}};
}
