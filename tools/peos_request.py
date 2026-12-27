"""Resolve current Japanese requests without retaining a length override.

This deterministic approximation never executes quoted or historical commands.
The caller may supply an explicit task when disambiguation requires context.
"""
from __future__ import annotations
import re
from dataclasses import dataclass

@dataclass(frozen=True)
class Decision:
    kind: str
    brief: bool
    length_basis: str
    kind_basis: str

def active_text(text: str) -> str:
    # A quoted request has no authority. Keep the surrounding active request,
    # Preserve the original text for the generator.
    text = re.sub(r'(?ms)^[ \t]*\x60{3}.*?^\s*\x60{3}[^\n]*|(?m:^[ \t]*>[^\n]*)|\x60[^\x60\n]*\x60','□',text)
    pairs={'｢':'｣','「':'」','『':'』','“':'”','‘':'’','"':'"'}
    stack=[]; out=[]
    for ch in text:
        if stack and ch==stack[-1]:
            stack.pop()
        elif ch in pairs:
            if not stack: out.append('□')
            stack.append(pairs[ch])
        elif not stack:out.append(ch)
    main=re.sub(r'[ \t　]+','', ''.join(out)).replace('?','？').replace('!','！')
    # Japanese indirect quotations can include a question mark before って.
    return re.sub(r'[^。！？、，\n]{1,140}[？！](?=って[^。！？、，\n]{0,16}(?:言われ|聞かれ|頼まれ|聞いてき|言ってた|聞いた|言った))','□',main)

# Recognise a requested length, not every mention of "一言". The caller may
# still use the host's existing typed task. Unrecognised wording defaults to
# normal length instead of changing the user's stored preference.
def pattern(*parts):
    return re.compile('|'.join('(?:'+s+')' for s in parts))

FUTURE = pattern(r'今後|これから(?:は|先)|次回|次の(?:返事|回答|返信|ターン|質問|応答)|次(?:は|から)',
                 r'来(?:週|月|年)(?:から|の返事|は)|以後の返事|次回以降|あとで|後で|明日(?:から|の返事|は)')
NOW = pattern(r'今回|今度は|今(?:だけ|の返事|の回答|は)|この(?:返事|回答|返信|ターン)|ここでは')
PAST = pattern(r'(?:って|と)(?:言っ|いっ|言わ|頼|お願い|教え|伝え|書|聞|訊|返|尋ね|相談)',
               r'(?:頼ん|尋ね|聞い|言っ|書い|指定し|相談し|お願いし|返し|答え|話し|まとめ|送っ)(?:た(?!ら|い|く|が)|でた|てた|てきた)',
               r'(?:言わ|聞か|頼ま|尋ねら)れ|という(?:話|意味|言葉|指定|お願い)|って(?:いう意味|話|意味|指定|指示|お願い)')
SHORT = pattern(
    r'(?:一言|ひとこと|ひと言|ひとことだけ|ひと文|[一二三123１２３](?:文字|文|行))(?:だけ|程度|くらい|ほど|以内)?(?:で|に)?',
    r'(?:短く|短めに?|短文で|手短に?|簡潔に?|端的に?|コンパクトに|簡単に|かいつまんで)',
    r'(?:要点|結論|答え|結果|名前|単語|番号|品名|商品名|日付|曜日|数字|時刻|数|一つ|ひとつ|[ぁ-ん]{1,8}か[ぁ-ん]{1,9}か)だけ(?:で)?',
    r'(?:理由|前置き|説明)(?:は|を)?(?:抜きで|なしで|省いて)')
CANCEL = pattern(r'普通の長さ|通常に戻|(?:今の指定|文字数|短文|長さの指定|一言指定)(?:は|を)?(?:取り消|撤回|解除)|(?:やっぱり|やはり)(?:取り消|撤回)|いつも(?:通り|どおり)|普段(?:通り|どおり)|普通に|詳しく|長めに|通常の長さで|元に戻して',
                 r'(?:短文指定|簡潔な返事)(?:は|を)?(?:解除|取消)|短くしなくていい|一言(?:で|じゃ)なくて')
NEG = pattern(r'^(?:は|も)?(?:なくて|しない|せず|じゃなく|はなく|いら|不要|する必要|しなく|なくても)',
              r'^(?:答え|返さ|まとめ|頼ま|書か)(?:ない|なく)|^(?:って|という|とは|の意味|の指定|の指示|の話)')
MENTION = pattern(r'(?:返す|答える|まとめる|言う|する|なる|話す|書く|指定|指示|お願い|頼む)(?:の|って|と|か|べき|ん|必要|わけ|もの|なら|時|場合|つもり|ように|は|で合って)',
                  r'適用|有効|解除|続く|引き継|いつまで|どこまで|次も|短文指定の|意味なの|正しい|ルール|なぜ|何故',
                  r'だった|だっけ|してた|にした|なった|てくれた|の話|という|頼んだ')
DIRECT = pattern(r'^(?:で|に)?(?:ね|よ|な|さ|お願い|頼む|頼める|いい|十分|大丈夫|OK|構わない|よろしく|返事|聞かせて|して|言って|くれる|ちょうだい|ください|くれ|もらえる|でいい|ていい|てね|にして|に絞って)',
                 r'^(?:どう思|どうす|どっち|どちら|何て|なんて|アドバイス|意見|相談|おすすめ|判定|選んで|決めて|どれ)',
                 r'教えて|聞かせて|答えて|お願い|挙げて|まとめて|言って|書いて|頼む|選んで|決めて|提案して|考えて|返して|助言して|送って|伝えて|出して|ちょうだい|ください|くれる|説明して')
DISTRIBUTIVE = re.compile(r'^(?:ずつ|づつ|ごと|毎|単位|ずつに|おき|目|あたり|当たり|につき|ずつ、)')
DECLINE_SHORT = re.compile(
    r'^(?:は|も)?(?:答え|返さ|返事(?:を)?せ|まとめ|済まさ|済ませ|すませ|すまさ|書か|言わ|説明せ|し|収め|絞ら|終わらせ|片付け|決め)'
    r'(?:ず|ぬ|ない|なく|んで)|^(?:は|も)?(?:せず|しない|しなく|じゃなく|ではなく|はなく|なくて|止めて|やめて)')
FUTURE_TOPIC = re.compile(r'(?:[何誰]|どちら|どっち|どれ|どこ|いつ(?!も)|どう|すべき|しよう|いいか|良いか|おすすめ)')
def current_length(text):
    # A question ends its own topic. A comma can bridge an adverbial fragment
    # and the instruction it governs, as in 次回は、短く。
    brief,basis=False,'DEFAULT'
    for sentence in re.split(r'[。！？\n；;]',text):
        future=False
        for part in re.split('[、,，]',sentence):
            if not part: continue
            now=NOW.search(part)
            later=FUTURE.search(part)
            if later or now:
                future=bool(later and (not now or later.start()>now.start()))
            if (future and later and re.match('来(?:週|月|年)は|明日は',later[0])
                    and FUTURE_TOPIC.search(part[later.end():])):
                first=SHORT.search(part)
                cue=FUTURE_TOPIC.search(part,later.end())
                if not first or cue.start()<first.start():future=False
            if future: continue
            # Keep explicit changes in textual order. A length embedded in
            # an input unit or a negated request is not a short-answer order.
            changes=[]
            for cancel in CANCEL.finditer(part):
                if not PAST.search(part[cancel.end():]) and not re.match('(?:なくて|は不要|しない|せず|しなく|なくても)',part[cancel.end():]):
                    changes.append((cancel.start(),False))
            for m in SHORT.finditer(part):
                left,tail=part[:m.start()],part[m.end():]
                if re.search('(?:文字|文|行)$',m[0]) and DISTRIBUTIVE.match(tail):continue
                if re.search('(?:この|あの|その|先頭の|最後の|最初の|冒頭の)$',left) and re.match('(?:を|の|は|が|について|だけを)',tail):continue
                if re.search('(?:一言|ひとこと|ひと言)$',m[0]) and tail.startswith(('ギャグ','ずつ','も','一句','一句ずつ')):continue
                if MENTION.search(tail) or PAST.search(tail):continue
                if re.search('さっき|前に|昨日|以前|前回',left) and not NOW.search(left) and not PAST.search(left):continue
                if DECLINE_SHORT.match(tail) or NEG.search(tail):
                    if not re.match('(?:って|という|とは|の意味|の指定|の指示|の話)',tail):
                        changes.append((m.start(),False))
                    continue
                if not tail and not brief and m[0] in {'一言','ひとこと','ひと言','一文','１文','1文'} and left and not re.search('(?:は|だけ|を|で|も|今|に)$',left):continue
                if not tail or SHORT.fullmatch(tail) or DIRECT.search(tail):
                    changes.append((m.start(),True))
            if changes:
                brief=max(changes)[1]
                basis='REQUEST_THIS_TURN' if brief else 'CANCELLED'
    return brief,basis

# A decision can be asked for during banter. Conversely a report of a choice
# or an instruction quoted by the user carries no new judgment request.
NO_REVIEW = pattern(
    r'(?:相談|助言|アドバイス|意見|判断|分析|提案|評価)(?:は|も|なんて)?(?:いらない|要らない|なし|不要|求めてない|しない|しなくて)',
    r'聞いて(?:ほしい|欲しい|くれたら|もらう|る)?だけ|聞くだけでいい',
    r'(?:決めた|選んだ|思った|相談した|してみた|しといた|という報告|[っい]てた|と聞かれた|してきた|てくれた)[よねな。！]*$')
DIRECT_JUDGMENT = pattern(r'理由をどう|どう思|教えて|考えて|成生なら|どっち[？。]|いいかな|いいと思う[？]|すべき|意見を聞|見てくれ')
CHOICE = pattern(r'どっち|どちら|どれが|選んで|選ぶ|選択|比較|投票して|決めて(?:ほし|欲し|くれ|よ|ね|[。！]|$)')
EVAL = pattern(r'(?:という|って)(?:こと|事|認識|理解|判断)で(?:いい|よい|良い|合って)|(?:検証|確認|対応|実施)済み(?:だよね|だよな|なの|？)|どう思|どうかな|どうかしら|[でてっ]どう[？。！]|変かな|(?:きつ|キツ|冷た|堅|固|硬|強|厳し|しつこ|くど|怖|まず|軽)(?:すぎた|すぎる|い|かった)(?:かしら|かな|？)|おかしいかな|変じゃ|問題ない|違和感|賛成',
               r'(?:率直な|正直な)(?:ところ|感想|意見|考え)|(?:長い|長すぎる|短い|短すぎる|しつこい|きつい|失礼|大丈夫|冷たい|無難|不自然|ありきたり|重い|堅い|変|くどい|よそよそしい|そっけない)(?:の|なの)?(?:かな|かしら|だろうか|と思う|？)',
               r'(?:する|える|返す|頼む|書く|話す)必要(?:は|が)?ある(?:の|かな|か|？)|(?:指定|お願い)(?:は|って)?.{0,8}(?:続く|有効|引き継ぐ)(?:の|か|？)|評価(?:して|は|を)|妥当|正しい|合って|大丈夫かな|どんな感じ|これでいい|判断(?:して|し|を)|判定(?:を|して)|本当(?:なの|？|$)',
               r'(?:あり|アリ|ダメ|まずい|自然|失礼)かな|(?:あり|アリ)だと思|失礼じゃ|大げさかな|(?:見える|見えた|聞こえる|聞こえた|感じる|伝わった)(?:かな|かしら|？)',
               r'(?:意見|感想|見立て)(?:を|が聞きたい|は|も)|(?:ないか|どうか)(?:見て|確認して|調べて)')
ADVICE = pattern(
    # Ask for a recommendation by the effect on another person, e.g. どう返したら喜ぶかな.
    r'(?:なんて|何て|どう|どんな|何を).{0,22}(?:たら|[えけげせてねべめれ]ば|いたら).{0,24}(?:かな|かしら|だろ|と思う|？)',
    r'(?:どう|なんて|何て).{0,12}(?:返したら|返そう|送ろう|伝えよう|言おう|話そう|しよう|報告しよう)',
    r'(?:なんて|何て|どう|どんな|どのように|どこを|どこに|何|なに|いつ|どれを).{0,35}(?:いい|良い|よさそう|良さそう|無難|自然|おすすめ|する|しよう|しよ|すれ|したら|した方|返す|言う|伝える|選ぶ|書く|送る|勧める|思う|すべき|報告|話す|正解|考える|言えば|言ったら|すれば|したら|返せば)',
    r'(?:たら|ほうが|方が|すれば|れば|ても|っても|ままで|こういう時|こういうとき|しちゃって).{0,6}(?:いい|良い|よさそう|平気|大丈夫|あり|アリ|どう|変かな)',
    r'(?:成生|あんた|あなた|君|お前)なら.{0,16}(?:どう|何|なんて|どれ|どこ|どっち|どんな)',
    r'相談(?:したい|したくて|に乗って|なんだ|だよ|がある|していい|にのって|お願い)|アドバイス|知恵を?貸して|案を出して|提案して',
    r'考えて(?:くれ|ほし|欲し|もら|みて|よ|ね|$)|文面を考えて|一緒に考え|背中を押して|おすすめ|お勧め|すべき|どうしよ|どうすれ|どうする|どうしたら')
ANALYSIS = pattern(r'なぜ|何故|どうして|原因|仕組み|見分け|分析|特定|理由(?:は|を|も|が|って|？|$)|(?:できる|作れる)(?:の|かな|？|$)|説明して')
def judgment(text):
    fallback='ORDINARY'
    for part in reversed(re.findall(r'[^。！？、,\n]+[。！？、,]?',text)):
        # A request followed by reported speech belongs to the quoted speaker.
        # A later request in the same clause can still be active.
        reported=list(PAST.finditer(part))
        if reported:
            tail=part[reported[-1].end():]
            if not DIRECT_JUDGMENT.search(tail) and not ADVICE.search(tail) and not EVAL.search(tail):
                continue
            part=tail
        if re.search('(?:って|と)(?:聞かれた|言われた|聞いた|尋ねた|相談された|聞いてた|言ってた)(?:んだ|んだって|よ|ね|な|けど|。|！)*$',part): continue
        if NO_REVIEW.search(part):
            if re.search('今は|やっぱり|聞くだけでいい|今の相談',part): return 'ORDINARY'
            continue
        if re.search(r'(?:必要|有効|適用|継続|期限|いつまで|どこまで)', part) and part.endswith('？'):
            return 'EVALUATION'
        if CHOICE.search(part): return 'CHOICE'
        if EVAL.search(part): return 'EVALUATION'
        if ADVICE.search(part): return 'CONSULTATION'
        if ANALYSIS.search(part): fallback='ANALYSIS'
    return fallback

def resolve(question, fixed=None):
    text=active_text(question)
    brief,basis=current_length(text)
    if fixed == 'FIXED_FORMAT':
        brief, basis = False, 'HOST_FORMAT'
    kind=fixed or judgment(text)
    origin='HOST_TYPED' if fixed else ('NO_DECISION_CUE' if kind=='ORDINARY' else 'CURRENT_REQUEST')
    return Decision(kind,brief,basis,origin)

def classify(question, fixed=None):
    d=resolve(question,fixed)
    return d.kind,d.brief,d.kind_basis

# Part of the scoped PEOS host interface.
