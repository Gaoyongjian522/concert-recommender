// 演出类型 -> 海报配色、图标与现场大图。
// 现场图位于 frontend/public/posters/，由前端直接以 /posters/xxx 引用，无需后端参与。
// 支持 9 大品类：演唱会 / Livehouse / 音乐节 / 话剧 / 音乐剧 / 相声 / 脱口秀 / 芭蕾舞剧 / 戏曲。
//
// 图片优先级（posterFor）：
//   1. 该场演出的专属海报 CONCERT_POSTERS（按演出 id，一场一图，永不撞图）
//   2. 后端返回的 poster_url
//   3. 艺人真实照片 ARTIST_POSTERS（按 concert.artist 精确匹配，兼容旧数据）
//   4. 剧目真实剧照 WORK_POSTERS（从标题里提取《剧目》匹配）
//   5. 品类氛围图（兜底）
import { ARTIST_POSTERS, WORK_POSTERS } from './artist-posters'
import { CONCERT_POSTERS } from './concert-posters'

export function categoryMeta(category = '') {
  const c = (category || '').toString()
  if (c.includes('Livehouse'))
    return { icon: '🎸', grad: 'linear-gradient(135deg,#ff8a00,#ff2d55)', tag: 'Livehouse', glow: '#ff8a00', poster: '/posters/livehouse.jpg' }
  if (c.includes('音乐节'))
    return { icon: '🎪', grad: 'linear-gradient(135deg,#ffb340,#ff2d55)', tag: '音乐节', glow: '#ff8a00', poster: '/posters/festival.jpg' }
  if (c.includes('话剧'))
    return { icon: '🎭', grad: 'linear-gradient(135deg,#c0392b,#e67e22)', tag: '话剧', glow: '#c0392b', poster: '/posters/drama.png' }
  if (c.includes('音乐剧'))
    return { icon: '🎶', grad: 'linear-gradient(135deg,#8e44ad,#2980b9)', tag: '音乐剧', glow: '#8e44ad', poster: '/posters/musical.png' }
  if (c.includes('相声'))
    return { icon: '🗣️', grad: 'linear-gradient(135deg,#16a085,#27ae60)', tag: '相声', glow: '#16a085', poster: '/posters/talk.png' }
  if (c.includes('脱口秀'))
    return { icon: '🎙️', grad: 'linear-gradient(135deg,#0984e3,#00b894)', tag: '脱口秀', glow: '#0984e3', poster: '/posters/talk.png' }
  if (c.includes('芭蕾'))
    return { icon: '💃', grad: 'linear-gradient(135deg,#fd79a8,#a29bfe)', tag: '芭蕾舞剧', glow: '#fd79a8', poster: '/posters/musical.png' }
  if (c.includes('戏曲'))
    return { icon: '🏮', grad: 'linear-gradient(135deg,#b71540,#e58e26)', tag: '戏曲', glow: '#b71540', poster: '/posters/drama.png' }
  // 默认：演唱会
  return { icon: '🎤', grad: 'linear-gradient(135deg,#ff2d55,#ff6b81)', tag: '演唱会', glow: '#ff2d55', poster: '/posters/concert.jpg' }
}

// 详情页图集：同一类型多张现场图交替展示，避免每场都一模一样。
export const GALLERY = [
  '/posters/crowd.jpg',
  '/posters/lights.jpg',
  '/posters/singer.jpg',
]

// 从演出标题中提取《剧目》名，如「《茶馆》·成都站」->「《茶馆》」
function workOf(concert) {
  const m = (concert?.title || '').match(/《[^》]+》/)
  return m ? m[0] : ''
}

// 根据演出（类型 + 艺人）挑一张图作为卡片/详情头图。
// 优先级：官方海报（后端抓下来的真图，poster_url）> 映射里的专属海报（官方优先，
// 官方图在前、合成图在后）> 运行期兜底 /posters/gen/{id}.jpg > 艺人图 > 剧目图 > 品类图。
export function posterFor(concert) {
  if (!concert) return '/posters/concert.jpg'
  const cid = concert.id || concert.concert_id
  // 1) 后端已抓到官方海报（真实宣传图），直接用它
  const official = String(concert.poster_url || '')
  if (official.startsWith('/posters/concerts/')) return official
  // 2) 映射文件：由 backend/app/posters.py 重建，官方图优先、缺图给合成图
  if (cid && CONCERT_POSTERS[String(cid)]) return CONCERT_POSTERS[String(cid)]
  // 3) 运行期新抓进来、映射里还没有的演出：按约定路径取专属合成图
  // （backend/app/posters.py 会为缺图场次生成 {id}.jpg，加载失败再退回品类图）
  if (cid) return `/posters/gen/${cid}.jpg?v=20261123`
  if (concert.poster_url) return concert.poster_url
  // 艺人真实照片（演唱会/Livehouse/音乐节/相声/脱口秀）
  if (concert.artist && ARTIST_POSTERS[concert.artist]) return ARTIST_POSTERS[concert.artist]
  // 剧目真实剧照（话剧/音乐剧/芭蕾/戏曲，标题里带《剧目》）
  const work = workOf(concert)
  if (work && WORK_POSTERS[work]) return WORK_POSTERS[work]
  return categoryMeta(concert.category).poster
}

// 这张图是不是官方海报（用于卡片角标、详情页图注）
export function isOfficialPoster(concert) {
  const p = posterFor(concert)
  return String(p).startsWith('/posters/concerts/')
}

export function galleryFor(concert) {
  // 详情页图集：头图（艺人/剧目真实图）+ 品类主图 + 氛围图，去重后取 3 张
  const meta = categoryMeta(concert?.category)
  const off = hashStr(concert?.artist || '') % GALLERY.length
  const rotated = [...GALLERY.slice(off), ...GALLERY.slice(0, off)]
  const all = [posterFor(concert), meta.poster, ...rotated]
  return [...new Set(all)].slice(0, 3)
}

function hashStr(s = '') {
  let h = 0
  for (let i = 0; i < s.length; i++) h = (h * 31 + s.charCodeAt(i)) >>> 0
  return h
}

// 票价档位 -> 直观价格区间（仅为演示，非真实票价）
// 档位名与生成器一致：看台票(低) -> 内场票(中) -> 前排票(高)
export function priceText(tier = '') {
  if (tier === '前排票') return '¥980 - ¥1880'
  if (tier === '内场票') return '¥580 - ¥980'
  if (tier === '看台票') return '¥180 - ¥580'
  return '以官方为准'
}

// ---------------- 地区名称规范化 ----------------
// 库里的省份是简称（"广东"）、城市不带后缀（"广州"），
// 展示时统一补成规范全称，避免出现「广东广州」这种半截地址。

// 直辖市：省份与城市同名，直接叫「北京市」
const MUNICIPAL = { 北京: '北京市', 上海: '上海市', 天津: '天津市', 重庆: '重庆市' }
// 特别行政区
const SAR = { 香港: '香港特别行政区', 澳门: '澳门特别行政区' }
// 自治区全称
const AUTONOMOUS_REGION = {
  内蒙古: '内蒙古自治区',
  广西: '广西壮族自治区',
  西藏: '西藏自治区',
  宁夏: '宁夏回族自治区',
  新疆: '新疆维吾尔自治区',
}
// 少数地级行政区是「州 / 地区」而非「市」，不能一律加"市"
const CITY_SPECIAL = {
  昌吉: '州', 巴音郭楞: '州', 伊犁: '州',
  塔城: '地区', 阿勒泰: '地区', 阿克苏: '地区', 喀什: '地区',
}

// 城市名 -> 规范名（"广州" -> "广州市"，"吉林市" 保持不变，自治州/地区用对应后缀）
// 注意：不能简单以"州"结尾判断，广州/杭州/兰州等都是地级市，只有自治州才例外，
// 所以例外情况走 CITY_SPECIAL 白名单。
export function cityLabel(city = '') {
  const c = (city || '').trim()
  if (!c) return ''
  if (c.endsWith('市')) return c // 已带"市"的不重复添加
  return CITY_SPECIAL[c] ? c + CITY_SPECIAL[c] : c + '市'
}

// 省份名 -> 规范全称（"广东" -> "广东省"，"新疆" -> "新疆维吾尔自治区"）
export function provinceLabel(province = '') {
  const p = (province || '').trim()
  if (!p) return ''
  if (MUNICIPAL[p]) return MUNICIPAL[p]
  if (SAR[p]) return SAR[p]
  if (AUTONOMOUS_REGION[p]) return AUTONOMOUS_REGION[p]
  return /(省|自治区|特别行政区)$/.test(p) ? p : p + '省'
}

// 省份 + 城市 -> 「xx省xx市」完整地址
// 例：广东/广州 -> 广东省广州市；北京/北京 -> 北京市；新疆/乌鲁木齐 -> 新疆维吾尔自治区乌鲁木齐市
export function regionLabel(province = '', city = '') {
  const p = (province || '').trim()
  const c = (city || '').trim()
  const pFull = provinceLabel(p)
  if (!pFull) return cityLabel(c)
  if (SAR[p] || MUNICIPAL[p]) return pFull // 直辖市、特别行政区不再细分
  if (!c) return pFull
  return pFull + cityLabel(c)
}
