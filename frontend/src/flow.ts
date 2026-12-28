export type DocInput={name:string;document:string;mode:string;query:string}
export const inputModes:Record<string,string>={label:'标签或表格键值',column:'表格整列',section:'章节正文',model:'按描述用模型提取'}
export type Step={evidence_scope?:'target'|'full'|'chapter';evidence_chapter?:string;evidence_images?:boolean;document?:string;pictures?:boolean;references?:string;chapter?:string;require_date?:boolean;source:string;field:string;tool:string;other:string;target:string;value:string;normalize:boolean}
export const tools:Record<string,string>={document:'直接核对材料',audit:'复用内置原始判定',reason:'自定义多字段模型判断',min:'数值不低于',max:'数值不超过',required:'非空',contains:'包含关键词',equals:'等于指定值',equal:'两个字段一致',not_equal:'两个字段不得相同',set:'集合一致',days:'日期间隔',semantic:'文本模型判断',vision:'原有图文核对（兼容）'}
export const newTools=Object.fromEntries(Object.entries(tools).filter(([key])=>key!=='vision'))
export function newStep(tool='required'):Step{
  return {tool,evidence_scope:'full',evidence_chapter:'',evidence_images:false,document:'',pictures:false,references:'',chapter:'',require_date:false,source:tool==='document'?'DOC':tool==='vision'?'YLBG-05':'',field:tool==='vision'?'图片清单':'',other:'',target:'',normalize:false,value:''}
}
export function describe(rule:{inputs?:DocInput[];steps?:Step[];join?:string}){
  if(!rule.steps?.length)return '无'
  if(rule.steps.length===1 && rule.steps[0].tool==='document'){
    const s=rule.steps[0]
    return [s.document||'未填写材料',s.chapter||'全文',s.evidence_scope==='full'?'辅助证据来自全文'+(s.evidence_images?'及图片章节 '+s.evidence_chapter:''):s.evidence_scope==='chapter'?'辅助章节 '+s.evidence_chapter+(s.evidence_images?'（含图片）':''):'仅目标范围',s.pictures?'逐图核对':'正文核对',s.references&&'关联 '+s.references,s.value].filter(Boolean).join(' · ')
  }
  return [...(rule.inputs||[]).map(x=>[x.document,inputModes[x.mode],x.name,x.query].join(' · ')),rule.join==='any'?'任一满足':'全部满足',...rule.steps.map((s,i)=>[i+1,tools[s.tool],s.document,s.pictures?"逐图核对":"",s.references,s.chapter,s.require_date?"核对日期":"",s.source,s.field,s.other,s.target,s.value,s.normalize?'忽略空白和大小写':''].filter(Boolean).join(' · '))].join('\n')
}
