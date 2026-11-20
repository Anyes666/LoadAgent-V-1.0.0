import * as T from 'three';

/**
 * P0 接触阴影：一张共享的径向渐变纹理，贴地的半透明面片。
 * 用于消除货物、车轮、货架与地面的“漂浮感”，不引入 SSAO 后处理开销。
 * 只改表现，不参与拾取、坐标与包围盒计算。
 */
let shadowTexture: T.CanvasTexture | null = null;

function texture(): T.CanvasTexture | null {
  if (shadowTexture) return shadowTexture;
  if (typeof document === 'undefined') return null;
  const canvas = document.createElement('canvas');
  canvas.width = 128; canvas.height = 128;
  const c = canvas.getContext('2d')!;
  const gradient = c.createRadialGradient(64, 64, 8, 64, 64, 62);
  gradient.addColorStop(0, 'rgba(0,0,0,0.85)');
  gradient.addColorStop(0.45, 'rgba(0,0,0,0.45)');
  gradient.addColorStop(0.75, 'rgba(0,0,0,0.12)');
  gradient.addColorStop(1, 'rgba(0,0,0,0)');
  c.fillStyle = gradient; c.fillRect(0, 0, 128, 128);
  shadowTexture = new T.CanvasTexture(canvas);
  shadowTexture.colorSpace = T.SRGBColorSpace;
  return shadowTexture;
}

/** 单个面片：中心位于局部原点，法线朝上，调用方设置 position.y。 */
export function contactShadow(width: number, depth: number, opacity = 0.55): T.Mesh | null {
  const map = texture();
  if (!map) return null;
  const material = new T.MeshBasicMaterial({
    map, transparent: true, opacity, depthWrite: false,
    polygonOffset: true, polygonOffsetFactor: -2, polygonOffsetUnits: -2,
  });
  const mesh = new T.Mesh(new T.PlaneGeometry(width, depth), material);
  mesh.rotation.x = -Math.PI / 2;
  mesh.castShadow = false; mesh.receiveShadow = false;
  mesh.name = 'contact-shadow';
  mesh.userData.noPick = true;
  return mesh;
}

/** 货物等实例化对象的批量阴影：与实例共用矩阵，只放大 footprints。 */
export function instancedContactShadow(count: number, opacity = 0.4): T.InstancedMesh | null {
  const map = texture();
  if (!map) return null;
  const material = new T.MeshBasicMaterial({
    map, transparent: true, opacity, depthWrite: false,
    polygonOffset: true, polygonOffsetFactor: -2, polygonOffsetUnits: -2,
  });
  const geometry = new T.PlaneGeometry(1, 1);
  geometry.rotateX(-Math.PI / 2);
  const mesh = new T.InstancedMesh(geometry, material, count);
  mesh.castShadow = false; mesh.receiveShadow = false;
  mesh.name = 'contact-shadow-instances';
  mesh.userData.noPick = true;
  mesh.frustumCulled = false;
  return mesh;
}

/** 释放共享纹理（场景卸载时调用一次即可，重复调用安全）。 */
export function disposeContactShadow(): void {
  shadowTexture?.dispose();
  shadowTexture = null;
}
