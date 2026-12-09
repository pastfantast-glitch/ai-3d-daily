// Public metadata from this request's GitHub response, never a token value.
export function credentialHealth(raw, now=new Date()){
 const value=typeof raw==='string'&&/^\d{4}-\d{2}-\d{2}[ T]/.test(raw)?Date.parse(raw):NaN;
 if(!Number.isFinite(value))return {credential_expires_on:null,credential_days_remaining:null,credential_status:'unknown',credential_status_note:'GitHub 未回傳可驗證的到期資訊；不能視為永不到期。'};
 const days=Math.ceil((value-now.getTime())/86400000);
 return {credential_expires_on:new Date(value).toISOString().slice(0,10),credential_days_remaining:days,
  credential_status:days<=0?'expired':days<=14?'expiring':'valid',
  credential_status_note:days<=0?'金鑰已到期，需輪替。':days<=14?`剩餘 ${days} 天，需更新伺服器金鑰。`:'期限由本次 GitHub 回應確認。'};
}
