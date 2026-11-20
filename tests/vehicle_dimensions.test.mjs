import test from 'node:test';
import assert from 'node:assert/strict';
import {vehicleDimensions} from '../src/centre3d/replay.ts';

const model={key:'PREVIEW-TEST',dataset:'DS-TEST',params:{},cargo:[],zones:[],tasks:[],lanes:['专线01','专线02'],cursor:0,vehicles:[]};
function vehicle(type,extra={}){return {id:'V-01',type,lane:'专线01',dock:1,arrival:0,departure:null,bay_index:1,loads:[],...extra}}

test('13米厢式半挂车不再回退成4.2米小箱货',()=>{
 const d=vehicleDimensions(vehicle('13米厢式半挂车'),model);
 assert.deepEqual(d.size,[13,2.45,2.6]);
 assert.match(d.basis,/车型尺寸表/);
});

test('常见车型按规格表取内尺寸，9.6/7.6优先于6米匹配',()=>{
 assert.equal(vehicleDimensions(vehicle('9.6米厢式货车'),model).size[0],9.6);
 assert.equal(vehicleDimensions(vehicle('7.6米厢式货车'),model).size[0],7.6);
 assert.equal(vehicleDimensions(vehicle('6.8米厢式货车'),model).size[0],6.8);
 assert.equal(vehicleDimensions(vehicle('17.5米平板半挂车'),model).size[0],17.5);
 assert.equal(vehicleDimensions(vehicle('4.2米厢式货车'),model).size[0],4.2);
});

test('未知车型保持旧4.2米回退',()=>{
 const d=vehicleDimensions(vehicle('未知车辆'),model);
 assert.equal(d.size[0],4.2);
 assert.match(d.basis,/默认展示车型/);
});

test('显式inner_m数组优先于车型表',()=>{
 const d=vehicleDimensions(vehicle('13米厢式半挂车',{inner_m:[12.5,2.4,2.55]}),model);
 assert.deepEqual(d.size,[12.5,2.4,2.55]);
});

test('已有装载结果时仍按Placement包络，不被车型表覆盖',()=>{
 const v=vehicle('13米厢式半挂车',{loads:[
  {placement:{x:0,y:0,z:0,dim_x:100,dim_y:100,dim_z:100}},
  {placement:{x:500,y:100,z:0,dim_x:180,dim_y:100,dim_z:100}},
 ]});
 const d=vehicleDimensions(v,model);
 assert.deepEqual(d.size,[6.8,2.4,2.5]);
 assert.match(d.basis,/Placement包络/);
});
