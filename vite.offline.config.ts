import {defineConfig} from 'vite';
export default defineConfig({define:{'process.env.NODE_ENV':JSON.stringify('production')},build:{outDir:'assets/offline',emptyOutDir:false,cssCodeSplit:false,lib:{entry:'src/OfflineViewer.tsx',name:'LoadAgentOffline',formats:['iife'],fileName:()=> 'viewer.js',cssFileName:'viewer'},sourcemap:false}});
