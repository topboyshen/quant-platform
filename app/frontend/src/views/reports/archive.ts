export interface Archive {
  total: number
  first_day: string | null
  last_day: string | null
}

export function archivePeriod({ first_day: first, last_day: last }: Archive) {
  if (!first || !last) return '未记录业务日期'
  return first === last ? first : `${first} 至 ${last}`
}
