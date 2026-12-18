'use strict';
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const ui=fs.readFileSync(require.resolve('../inspector/app.js'),'utf8');
const stub={addEventListener(){},querySelector(){return {content:''}}};
const context={document:stub,window:stub,sessionStorage:{getItem(){return null}}};
const {allocate,plan,draw,summary}=vm.runInNewContext(ui+'\n;sampling',context);
const equal=(a,b)=>assert.deepEqual(structuredClone(a),b);
const rows=Array.from({length:27},(_,i)=>({
  id:String(i),scene:i<2?'甲':i<12?'乙':'丙',tier:i%2?'高':'低',
  dims:i%3?['意图','回复']:['工具'],combo:i%3?'意图 + 回复':'工具'
}));
const base={axis:'scene',filters:{},mode:'balanced',size:12,unit:'count',quotas:new Map()};
const sizes=p=>Array.from(p.groups,g=>g.n);
assert.deepEqual(sizes(plan(rows,base)),[2,5,5]);
equal(allocate([1,4,5],7,'proportional'),[1,3,3]);
equal(allocate([0,0],0,'balanced'),[0,0]);
assert.deepEqual(sizes(plan(rows,{...base,size:1,priority:new Map([['甲',2],['乙',1],['丙',0]])})),[0,0,1]);
for(const mode of ['balanced','proportional','random']){
  for(let size=1;size<=rows.length;size++){
    const p=plan(rows,{...base,mode,size});
    const sample=draw(p);
    assert.equal(new Set(sample).size,size);
    assert.equal(sample.length,size);
    if(mode!=='random')for(const g of p.groups)assert.equal(g.ids.filter(i=>sample.includes(i)).length,g.n);
  }
}
const small=plan(rows,{...base,filters:{tier:'低',dim:'工具'},size:21,unit:'percent'});
assert.equal(small.pool.length,5);
assert.equal(small.count,2);
assert.ok(draw(small).every(i=>Number(i)%6===0));
assert.equal(plan(rows,{...base,size:100,unit:'percent',axis:'combo'}).groups.length,2);
const manual={...base,mode:'custom',quotas:new Map([['乙',2],['丙',1]])};
assert.deepEqual(sizes(plan(rows,manual)),[0,2,1]);
assert.equal(draw(plan(rows,manual)).length,3);
for(const options of [{size:''},{size:0},{size:3.5},{size:28},{size:101,unit:'percent'},
  {filters:{scene:'不存在'}},{mode:'custom'},...[-1,3,0.1,''].map(n=>({mode:'custom',quotas:new Map([['甲',n]])}))]){
  assert.throws(()=>draw(plan(rows,{...base,...options})));
}
equal(summary({items:[{r:{hints:['a','b']},mark:'todo'},{r:{hints:[]},mark:'issue'}]}),
  {all:2,hints:1,todo:1,ok:0,issue:1});
console.log('OK: quotas, bounds, filters, rounding, sampling without replacement, separate hints and verdicts');
