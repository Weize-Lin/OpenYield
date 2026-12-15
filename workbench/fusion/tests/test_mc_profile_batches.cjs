const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const source=fs.readFileSync(__dirname+'/../public/app.js','utf8');
const handler=source.slice(source.indexOf('  function writeForm(event) {'),source.indexOf('  async function validateConfig()'));
function check(touched,expected){
 const config={experiment:{case:'sram_6t_hold_snm',corner:'TT',vdd:1,temperature_c:27,relative_std:.05,batch_size:64,circuit:{variation_mode:'custom'}},budget_per_algorithm:100,max_algorithm_draws:100,seeds:[1],estimators:[{id:'mc17',algorithm:'mc',configuration_name:'17',parameters:{batch_size:17}},{id:'mc32',algorithm:'mc',configuration_name:'32',parameters:{batch_size:32}}]};
 const vals={operation:'hold_snm',cell:'6t',corner:'TT',vdd:'1',temperature:'27',std:'.05',threshold:'327.65',batch:'64',variation:'custom',rows:'1',cols:'1','target-row':'0','target-col':'0',equivalent:'0',budget:'200','draw-cap':'100',seeds:'1'};
 const el={};const $=id=>el[id]||=( {value:vals[id]||'',checked:id==='alg-mc'} );let saved;const errors=[];
 const context={JSON,Number,Set,state:{touched:new Set(touched)},$,restrictions(){},readConfig:()=>config,assertConfig(){},number:id=>Number($(id).value),names:['mc'],clone:v=>JSON.parse(JSON.stringify(v)),applyConfig:v=>saved=JSON.parse(JSON.stringify(v)),feedback:e=>errors.push(e),errorText:e=>e.message};
 vm.createContext(context);vm.runInContext(handler+'\nwriteForm({preventDefault(){}})',context);
 assert.deepEqual(errors,[]);assert.deepEqual(saved.estimators.map(p=>p.parameters.batch_size),expected);
}
check(['budget'],[17,32]);check(['batch'],[64,64]);
console.log('MC_PROFILE_BATCH_PRESERVATION_OK');
