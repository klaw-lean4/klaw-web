-- PDF 조판용 pandoc Lua 필터 (docs/guide, klaw-tools guide-build 가 쓴다)
-- 1. 코드 블록: 탭을 열 위치 기준으로 펼치고, 긴 줄을 표시 폭 기준으로 접으며, 펜스 언어·속성·식별자와 빈 블록을 보존한다.
-- 2. 인라인 코드: 같은 통합 글꼴 분류 + 연속 공백 보존 + 긴 식별자 줄바꿈 허용.
-- 3. 본문·제목 글자: 본문(Str), 코드(CodeBlock·Code), 제목(header.tex \guidesymclass)이 완전히 동일한
--    단일 BMP 기호표(SYM_SINGLE + SYM_RANGES)를 공유하며, 제목 안 기호는 PDF 책갈피에서 소실되지 않게 원문 문자를 유지한다.
-- 기본 TeX 배포판에 있는 fancyvrb 만 쓴다 (fvextra 없이).

local WRAP = 92 -- 코드 블록 한 줄의 최대 칸 수 (전각·한글·넓은 이모지 = 2칸)

-- 단일 BMP 기호표: 본문(Str), 코드(CodeBlock·Code), 제목(header.tex \guidesymclass)이 1:1로 공유한다.
-- 1) 상자 그림 문자(0x2500..0x257F)와 기본 인용부호(0x2018..0x201D)는 고정폭 열 정렬과 주 글꼴 조판을 위해 기본 글꼴에 둔다.
-- 2) 보충 평면 넓은 이모지(0x1F300..0x1FAFF)는 BMP 기술 기호 글꼴(DejaVu Sans, Segoe UI Symbol)에 글리프가 없고
--    해설서 작성 규칙상 사용하지 않으므로 display_width(2칸)에서만 폭을 세고 is_sym 에서는 제외한다.
--    만약 글꼴에 없는 문자가 제목이나 본문에 들어오면 header.tex 의 \tracinglostchars=3 이 동일하게 빌드를 실패시킨다.
local SYM_SINGLE = {
  [0x00A7] = true, -- §
  [0x00AC] = true, -- ¬
  [0x00B1] = true, -- ±
  [0x00B2] = true, -- ²
  [0x00B3] = true, -- ³
  [0x00B7] = true, -- ·
  [0x00B9] = true, -- ¹
  [0x00D7] = true, -- ×
  [0x00F7] = true, -- ÷
}

local SYM_RANGES = {
  { 0x0370, 0x03FF }, -- 그리스 문자 (α, ε, λ 등)
  { 0x2010, 0x2015 }, -- 하이픈·대시 (–, —)
  { 0x2020, 0x2027 }, -- 불릿·줄임표 (•, …)
  { 0x2030, 0x205E }, -- 일반 문장부호 기호 (‰, ′, ″, ※ 등)
  { 0x2070, 0x209F }, -- 위·아래 첨자 (₀, ₁, ₂ 등)
  { 0x2100, 0x214F }, -- 글자꼴 기호 (ℕ, ℚ, ℝ, ℤ 등)
  { 0x2190, 0x23FF }, -- 화살표·수학 연산자·기술 기호 (→, ⇒, ∀, ∃, ∈, ∉, −, ∘, ∧, ∨, ≤, ≥, ⊆, ⊢, ⊨ 등)
  { 0x25A0, 0x27BF }, -- 도형·기타 기호 (►, ◄, ▼, △, ○ 등)
  { 0x27C0, 0x27FF }, -- 수학 괄호·긴 화살표 (⟦, ⟧, ⟨, ⟩, ⟶, ⟺ 등)
  { 0x2900, 0x2AFF }, -- 보충 화살표·수학 연산자 (⤇, ⧺ 등)
}

local function is_halfwidth_cjk(cp)
  return (cp >= 0xFF61 and cp <= 0xFFDC) or (cp >= 0xFFE8 and cp <= 0xFFEE)
end

local function is_cjk_font(cp)
  -- 반각 가타카나·반각 한글·반각 기호(0xFF61..0xFFDC, 0xFFE8..0xFFEE)도 라틴 고정폭(DejaVu Sans Mono, Consolas)에는
  -- 글리프가 없으므로 CJK 고정폭 글꼴로 조판하되, display_width 에서는 1칸으로 계산한다.
  return (cp >= 0x1100 and cp <= 0x11FF)     -- 한글 자모
      or (cp >= 0x3130 and cp <= 0x318F)     -- 한글 호환 자모
      or (cp >= 0xA960 and cp <= 0xA97F)     -- 한글 자모 확장-A
      or (cp >= 0xAC00 and cp <= 0xD7A3)     -- 한글 음절
      or (cp >= 0xD7B0 and cp <= 0xD7FF)     -- 한글 자모 확장-B
      or (cp >= 0x2460 and cp <= 0x24FF)     -- 원문자 (①..⑤ 등)
      or (cp >= 0x3000 and cp <= 0x303F)     -- 한중일 문장부호 (「」〈〉 등)
      or (cp >= 0x3040 and cp <= 0x30FF)     -- 히라가나·가타카나
      or (cp >= 0x31F0 and cp <= 0x31FF)     -- 가타카나 확장
      or (cp >= 0x3400 and cp <= 0x4DBF)     -- CJK 통합 한자 확장-A
      or (cp >= 0x4E00 and cp <= 0x9FFF)     -- CJK 통합 한자
      or (cp >= 0xF900 and cp <= 0xFAFF)     -- CJK 호환 한자
      or (cp >= 0xFF01 and cp <= 0xFF60)     -- 전각 ASCII
      or (cp >= 0xFFE0 and cp <= 0xFFE6)     -- 전각 기호 (￥ 등)
      or is_halfwidth_cjk(cp)                -- 반각 가타카나·한글 (폭은 1칸)
      or (cp >= 0x20000 and cp <= 0x323AF)   -- CJK 통합 한자 확장 B~I
end

local function is_zero_width(cp)
  return (cp >= 0x0300 and cp <= 0x036F)
      or (cp >= 0x200B and cp <= 0x200F)
      or (cp >= 0xFE00 and cp <= 0xFE0F)
end

local function is_wide_emoji(cp)
  return (cp >= 0x1F300 and cp <= 0x1FAFF)
end

local function is_sym(cp)
  if is_cjk_font(cp) or is_zero_width(cp) then return false end
  if SYM_SINGLE[cp] then return true end
  for i = 1, #SYM_RANGES do
    local r = SYM_RANGES[i]
    if cp >= r[1] and cp <= r[2] then return true end
  end
  return false
end

local function display_width(cp)
  if is_zero_width(cp) then return 0 end
  if is_halfwidth_cjk(cp) then return 1 end
  if is_cjk_font(cp) or is_wide_emoji(cp) then return 2 end
  return 1
end

local function expand_tabs(line)
  if not line:find("\t", 1, true) then return line end
  local out, col = {}, 0
  for _, cp in utf8.codes(line) do
    if cp == 9 then
      local pad = 4 - (col % 4)
      for _ = 1, pad do out[#out + 1] = " " end
      col = col + pad
    else
      out[#out + 1] = utf8.char(cp)
      col = col + display_width(cp)
    end
  end
  return table.concat(out)
end

local function esc_verbatim_char(cp)
  if cp == 92 then return "\\gbs{}" end
  if cp == 123 then return "\\glb{}" end
  if cp == 125 then return "\\grb{}" end
  return utf8.char(cp)
end

-- 고정폭 문맥(코드 블록)의 글자 열을 글꼴별 묶음으로 바꾼다. commandchars=\\\{\} 아래에서 쓴다.
local function mono_runs(s)
  local out, cur, cls = {}, {}, nil
  local function flush()
    if #cur > 0 then
      local t = table.concat(cur)
      if cls == "han" then
        t = "\\gmhan{" .. t .. "}"
      elseif cls == "sym" then
        t = "\\gmsym{" .. t .. "}"
      end
      out[#out + 1] = t
    end
    cur = {}
  end
  for _, cp in utf8.codes(s) do
    local c = "plain"
    if is_cjk_font(cp) then
      c = "han"
    elseif is_sym(cp) then
      c = "sym"
    end
    if c ~= cls then flush(); cls = c end
    cur[#cur + 1] = esc_verbatim_char(cp)
  end
  flush()
  return table.concat(out)
end

local function wrap_line(line)
  local parts, cur, w = {}, {}, 0
  for _, cp in utf8.codes(line) do
    local cw = display_width(cp)
    if w + cw > WRAP and #cur > 0 then
      parts[#parts + 1] = utf8.char(table.unpack(cur))
      cur, w = { 32, 32, 32, 32 }, 4
    end
    cur[#cur + 1] = cp
    w = w + cw
  end
  parts[#parts + 1] = utf8.char(table.unpack(cur))
  return parts
end

local function tex_escape(cp)
  local map = {
    [92] = "\\textbackslash{}",
    [123] = "\\{",
    [125] = "\\}",
    [36] = "\\$",
    [38] = "\\&",
    [35] = "\\#",
    [94] = "\\textasciicircum{}",
    [95] = "\\_",
    [37] = "\\%",
    [126] = "\\textasciitilde{}",
  }
  return map[cp] or utf8.char(cp)
end

local function tex_escape_str(s)
  local out = {}
  for _, cp in utf8.codes(s) do
    if is_cjk_font(cp) then
      out[#out + 1] = "{\\XeTeXinterchartokenstate=0\\guidehanmono " .. tex_escape(cp) .. "}"
    elseif is_sym(cp) then
      out[#out + 1] = "\\gsym{" .. tex_escape(cp) .. "}"
    else
      out[#out + 1] = tex_escape(cp)
    end
  end
  return table.concat(out)
end

local IGNORED_LANG_CLASSES = {
  text = true,
  plain = true,
  txt = true,
  numberLines = true,
  ["number-lines"] = true,
}

local function render_codeblock(el)
  if not FORMAT:match("latex") then return nil end

  local number_lines = false
  local lang_label = nil
  for _, cls in ipairs(el.classes or {}) do
    if cls == "numberLines" or cls == "number-lines" then
      number_lines = true
    elseif not lang_label and not IGNORED_LANG_CLASSES[cls] then
      lang_label = cls
    end
  end

  local attrs = el.attributes or {}
  if attrs.numberLines == "true" or attrs.numberLines == "yes" or attrs.numbers == "left" then
    number_lines = true
  end
  local start_from = attrs.startFrom and attrs.startFrom:match("^(%d+)$") or nil
  local title = attrs.title or attrs.caption

  local opts = {
    "commandchars=\\\\\\{\\}",
    "fontsize=\\small",
    "frame=leftline",
    "framerule=0.6pt",
    "rulecolor=\\color{guiderule}",
    "xleftmargin=4pt",
    "framesep=6pt",
  }
  if number_lines then
    opts[#opts + 1] = "numbers=left"
    opts[#opts + 1] = "numbersep=6pt"
    if start_from then
      opts[#opts + 1] = "firstnumber=" .. start_from
    end
  end

  local prefix = {}
  if el.identifier and el.identifier ~= "" then
    prefix[#prefix + 1] = "\\hypertarget{" .. tex_escape_str(el.identifier) .. "}{}%"
  end
  local badge_parts = {}
  if lang_label and lang_label ~= "" then
    badge_parts[#badge_parts + 1] = lang_label
  end
  if title and title ~= "" then
    badge_parts[#badge_parts + 1] = title
  end
  if #badge_parts > 0 then
    prefix[#prefix + 1] = "{\\par\\smallskip\\noindent\\scriptsize\\sffamily\\color{guiderule}"
      .. tex_escape_str(table.concat(badge_parts, " · "))
      .. "\\par\\nopagebreak\\vspace{-3pt}}"
  end

  local raw_text = el.text or ""
  local lines = {}
  if raw_text ~= "" then
    -- 끝 개행 하나만 벗겨 빈 코드 블록과 마지막 줄 개행이 가짜 빈 줄을 만들지 않게 한다.
    local trimmed = raw_text:gsub("\r?\n$", "")
    for line in (trimmed .. "\n"):gmatch("(.-)\r?\n") do
      line = expand_tabs(line)
      if line == "" then
        lines[#lines + 1] = ""
      else
        for _, p in ipairs(wrap_line(line)) do
          lines[#lines + 1] = mono_runs(p)
        end
      end
    end
  end

  local body = #lines > 0 and ("\n" .. table.concat(lines, "\n") .. "\n") or "\n"
  local pre = #prefix > 0 and (table.concat(prefix, "\n") .. "\n") or ""
  return pandoc.RawBlock(
    "latex",
    pre .. "\\begin{Verbatim}[" .. table.concat(opts, ",") .. "]" .. body .. "\\end{Verbatim}"
  )
end

local BREAK_AFTER = {
  [47] = true, -- /
  [46] = true, -- .
  [95] = true, -- _
  [44] = true, -- ,
  [45] = true, -- -
  [58] = true, -- :
  [59] = true, -- ;
  [92] = true, -- \
}

local function render_code(el)
  if not FORMAT:match("latex") then return nil end
  local out, cur, cls = {}, {}, nil
  local function flush()
    if #cur > 0 then
      local t = table.concat(cur)
      if cls == "han" then
        t = "{\\guidehanmono " .. t .. "}"
      elseif cls == "sym" then
        t = "{\\guidesymmono " .. t .. "}"
      end
      out[#out + 1] = t
    end
    cur = {}
  end

  local cps = {}
  for _, cp in utf8.codes(el.text) do
    cps[#cps + 1] = cp
  end
  local long = #cps > 16

  for i, cp in ipairs(cps) do
    local c = "plain"
    if is_cjk_font(cp) then
      c = "han"
    elseif is_sym(cp) then
      c = "sym"
    end
    if c ~= cls then flush(); cls = c end
    local t
    if cp == 32 then
      -- 연속 공백이나 앞뒤 공백이 \texttt 안에서 한 칸으로 접히지 않도록 고정폭 공백(~)으로 보존한다.
      local prev_sp = (i == 1) or (cps[i - 1] == 32)
      local next_sp = (i == #cps)
      t = (prev_sp or next_sp) and "~" or " "
    else
      t = tex_escape(cp)
    end
    if long and BREAK_AFTER[cp] then
      t = t .. "\\allowbreak{}"
    end
    cur[#cur + 1] = t
  end
  flush()
  return pandoc.RawInline(
    "latex",
    "{\\XeTeXinterchartokenstate=0\\texttt{" .. table.concat(out) .. "}}"
  )
end

local function render_str(el)
  if not FORMAT:match("latex") then return nil end
  local has = false
  for _, cp in utf8.codes(el.text) do
    if is_sym(cp) then has = true; break end
  end
  if not has then return nil end
  local res, buf = {}, {}
  local function flush()
    if #buf > 0 then
      res[#res + 1] = pandoc.Str(table.concat(buf))
      buf = {}
    end
  end
  for _, cp in utf8.codes(el.text) do
    if is_sym(cp) then
      flush()
      res[#res + 1] = pandoc.RawInline("latex", "\\gsym{" .. tex_escape(cp) .. "}")
    else
      buf[#buf + 1] = utf8.char(cp)
    end
  end
  flush()
  return res
end

local function has_non_ascii(s)
  for _, cp in utf8.codes(s) do
    if cp > 127 then return true end
  end
  return false
end

local function render_header(el)
  if not FORMAT:match("latex") then return nil end
  -- 제목 안의 일반 문자열(Str)은 RawInline 으로 바꾸지 않고 원문 UTF-8 로 유지해
  -- PDF 책갈피(\texorpdfstring 둘째 인자)에서 기호가 빠지지 않게 한다 (글꼴 전환은 header.tex 가 처리).
  -- 제목 안 인라인 코드에 비ASCII 글자(한글·기호)가 있을 때만 render_code 로 감싼다.
  el.content = el.content:walk({
    Code = function(c)
      if has_non_ascii(c.text) then
        return render_code(c)
      end
      return nil
    end,
  })
  return el, false
end

return {
  {
    traverse = "topdown",
    Header = render_header,
    CodeBlock = render_codeblock,
    Code = render_code,
    Str = render_str,
  },
}
