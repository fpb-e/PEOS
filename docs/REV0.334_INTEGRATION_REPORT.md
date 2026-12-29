# rev0.334　五正本への反映

受入基底 rev0.333 の444件の規則IDと担当文書を維持し、33件の規則を更新しました。変更前後の照合値は [規則差分](../admin/REV0.334_RULE_DELTA.json)、要求と担当文書の対応は [要求追跡表](../admin/REV0.334_REQUIREMENT_TRACEABILITY.json) に記録しています。

| 要求 | 担当文書と規則 | 変更点 |
| --- | --- | --- |
| REV334-01 | [DESIGNDOC](../prompt/PEOS_CURRENT_DESIGNDOC_JP.md) · `DESIGN.ACCEPTANCE.LIVE_EVIDENCE_LEDGER` | 通常時と再起動直後に同じ発言を割り付ける試験では、目的を伏せ、常設指示と権限の条件をそろえる。準備試行、プログラムからの直接呼出し、モデルの自発呼出しを分ける。模擬環境の成績を実サービスの稼働率や三つの独立モデルの実行証拠に使わない。 |
| REV334-02 | [DESIGNDOC](../prompt/PEOS_CURRENT_DESIGNDOC_JP.md) · `DESIGN.PREPROCESS.EXTERNAL_ORCHESTRATOR_BOUNDARY` | ホストは完全版の導入時と再開時に、最初の発言を渡す前に同じ常設指示を一度だけ適用する。会話への入力を受ける側が receive を呼んで Session.dispatch へ渡す。指示やプログラムの配布からホストによる強制実行を推定しない。 |
| REV334-03 | [DESIGNDOC](../prompt/PEOS_CURRENT_DESIGNDOC_JP.md) · `DESIGN.PREPROCESS.VERSION_PINNED_TRANSACTION` | 台帳と会話別チェックポイントの版を分ける。版照会、保存、再取得の各要求の直前と応答直後を同じ単調時計で測る。重なった待ち区間は一度だけ数え、全体からその和集合の長さを引いた時間を待ち区間外のホスト処理とする。並行する合議や事前検査を加算せず、通信と保存先内部の所要時間を測定なしに分割しない。 |
| REV334-04 | [DESIGNDOC](../prompt/PEOS_CURRENT_DESIGNDOC_JP.md) · `DESIGN.RUNTIME.BINDING_STATE_MACHINE` | 実行コード、台帳、会話別のチェックポイントと確認済みの版を一時作業先の外に保持する。認証済みの利用者、会話、保存先、コードの版と照合値を確認して復元する。作業先の変更、本文や呼称を識別の根拠にしない。 |
| REV334-05 | [DESIGNDOC](../prompt/PEOS_CURRENT_DESIGNDOC_JP.md) · `DESIGN.TIME.COVERAGE_AUDITOR` | 対象発言を受付とは独立に記録し、初回の環境を通常時と再起動直後に分ける。発言ごとに回答前の自発到達、権限確認後の到達、未到達、原因不明を記録する。自発到達数と同期成功数をそれぞれ全対象数で割り、到達した発言に限った同期成功率も分母を添えて示す。分母がゼロの区分は算出しない。 |
| REV334-06 | [DESIGNDOC](../prompt/PEOS_CURRENT_DESIGNDOC_JP.md) · `DESIGN.TIME.VERSIONED_APPEND_IDEMPOTENCY_MODEL` | 登録済みの会話で実行環境が変わっても、同じ受信イベントには同じ識別子を使う。同文の別発言には別の識別子を割り当てる。同じ識別子の本文が異なる場合は保留し、確定済みの入力を再配送されても追記しない。 |
| REV334-07 | [LOG_ANTHOLOGY](../prompt/PEOS_CURRENT_LOG_ANTHOLOGY_JP.md) · `FIXTURE.BAD.GOOD.PAIR` | 合成例。母モードの相づちと一般モードの挨拶をそれぞれ処理する。三役がそろっても別発言の受領値なら通常送出を保留する。同じ発言の所見と受領値を確認できたときだけ、対応する回答を送出できる。 |
| REV334-08 | [LOG_ANTHOLOGY](../prompt/PEOS_CURRENT_LOG_ANTHOLOGY_JP.md) · `FIXTURE.PREPROCESS.EIGHT_PASS_THEN_FAIL` | 合成例。計測対象のうち一件で回答前に受付を呼ばず、後で追補しても初回の未到達を残す。権限確認を経て到達した例を自発到達に含めない。直接呼出しで同期に成功した場合も、自発呼出し率の分子と分母には加えない。 |
| REV334-09 | [LOG_ANTHOLOGY](../prompt/PEOS_CURRENT_LOG_ANTHOLOGY_JP.md) · `FIXTURE.RESTORE.SOURCE_SYNC_ONLY_NO_REPLAY` | 合成例。登録済みの会話で作業先を空の別ディレクトリに切り替え、最初の通常発言から会話と連番を保つ。同一イベントの再配送で追記は増えず、古いチェックポイント、別会話、改変されたコードでは台帳を書き換えない。 |
| REV334-10 | [LOG_ANTHOLOGY](../prompt/PEOS_CURRENT_LOG_ANTHOLOGY_JP.md) · `FIXTURE.TIME.LEDGER_A_TO_J` | 合成例。音声の一括記録後に通常テキストを受け、確認済みの音声差分だけならその続きに一件追記する。旧行の書換え、別会話の差分や種別不明の行が混じれば自動追随を保留する。観測時刻が不明な行には時刻を補わない。 |
| REV334-11 | [PAPER](../prompt/PEOS_CURRENT_PAPER_JP.md) · `PHILOSOPHY.MAGI` | 完全版では本人・母・一般の各モードで、通常の挨拶や相づちにも同じ三役の検討を求める。口調や説明の詳しさは相手と用件に合わせる。 |
| REV334-12 | [PAPER](../prompt/PEOS_CURRENT_PAPER_JP.md) · `PHILOSOPHY.RUNTIME.READ_IS_NOT_BIND` | 常設指示は作業先が失われた後にも参照できるようにする。規則を読めること、発言ごとの受付、台帳の同期、生成側の受領をそれぞれの証拠で判断する。配布した時点で既設の会話が更新されたとはみなさない。 |
| REV334-13 | [PAPER](../prompt/PEOS_CURRENT_PAPER_JP.md) · `PHILOSOPHY.TIME.CASUAL_IS_STILL_A_TURN` | 環境を再起動した直後でも、同じ会話への短い返事はその続きとして扱う。直前の文脈を確かめられないときは未確認の部分を残し、別の会話で穴埋めしない。 |
| REV334-14 | [RUNTIME_GUARD](../prompt/PEOS_CURRENT_RUNTIME_GUARD_JP.md) · `RUNTIME.BINDING.POSITIVE_EVIDENCE_BOOT_GATE` | 同一会話の復帰には、認証済みの利用者と会話、台帳、チェックポイントの識別子と確認済みの版、実行コードの一致を要する。作業先が空でも新規登録へ移らず、確認できない状態を別の登録で上書きしない。 |
| REV334-15 | [RUNTIME_GUARD](../prompt/PEOS_CURRENT_RUNTIME_GUARD_JP.md) · `RUNTIME.MAGI.DELTA_ONLY` | 完全版の有効範囲は導入済みの動作モードで判定する。母・一般モードでも三役が同じ依頼を一件ずつ検討し、所見を含む入力が生成側に届いたことを確かめる。生成側へ渡す正本の分量によって合議を省略しない。 |
| REV334-16 | [RUNTIME_GUARD](../prompt/PEOS_CURRENT_RUNTIME_GUARD_JP.md) · `RUNTIME.PREPROCESS.ENTRY_ATOMIC_CAPTURE_COMMIT` | 完全版では共通受付 receive に、ホストが確認した会話と受信イベントを渡す。再起動後も最初の通常発言で同じ会話の状態を検証し、Session.dispatch に合流する。再開の準備による試験追記はしない。 |
| REV334-17 | [RUNTIME_GUARD](../prompt/PEOS_CURRENT_RUNTIME_GUARD_JP.md) · `RUNTIME.PREPROCESS.NEW_FILE_ID_READBACK` | 音声の一括追記後は、保存先、会話、既存部分の全バイト、追加行の種別と連続性を検査する。許可された音声差分だけを確認できれば最新の版に追随し、次のテキストを一度だけ同期して再取得する。履歴や差分が一致しなければ上書きを保留する。 |
| REV334-18 | [RUNTIME_GUARD](../prompt/PEOS_CURRENT_RUNTIME_GUARD_JP.md) · `RUNTIME.PREPROCESS.PRE_FINAL_BARRIER` | 再開後も今回の処理票、三役の対象、生成側が実際に受け取った所見込みの入力を照合する。送出側の期待値を受領値に転記しない。保留から復帰するときは確定済みの追記を繰り返さず、未確認の段階だけを検査する。 |
| REV334-19 | [RUNTIME_GUARD](../prompt/PEOS_CURRENT_RUNTIME_GUARD_JP.md) · `RUNTIME.TIME.LEDGER_IDEMPOTENT_VERSIONED_APPEND` | 台帳の更新要求を送る前に、同じ会話とイベントの未決状態を永続化する。応答を失ったときは元の保存結果を照会し、確定するまで再送を保留する。チェックポイントの更新結果も同様に照会する。 |
| REV334-20 | [RUNTIME_GUARD](../prompt/PEOS_CURRENT_RUNTIME_GUARD_JP.md) · `RUNTIME.TIME.NO_BACKFILL_CURRENT_TAB` | 許可された追補は元の発言と出典を特定し、追補済みの行を除く。観測時刻が不明なら欠測を保ち、追補の時刻や前後の発言時刻で代用しない。過去の未到達や未確認を追補で成功に変更しない。 |
| REV334-21 | [RUNTIME_GUARD](../prompt/PEOS_CURRENT_RUNTIME_GUARD_JP.md) · `RUNTIME.TIME.PER_TURN_REARM` | 音声の一括記録は別途許可された処理として区別し、音声字幕を通常テキストとして再処理しない。明示停止が続いていなければ、次の通常テキストで受付と台帳の検査を自動で再開する。 |
| REV334-22 | [RUNTIME_GUARD](../prompt/PEOS_CURRENT_RUNTIME_GUARD_JP.md) · `RUNTIME_GUARD.REV315.PRE_001` | 本体・分体の完全版では、会話の初回、継続、再起動直後のいずれも、回答前に共通受付を呼んで今回の処理票を確認する。保存応答と保存版の独立再取得、三役の合議と生成側の受領をそれぞれ確認する。 |
| REV334-23 | [RUNTIME_GUARD](../prompt/PEOS_CURRENT_RUNTIME_GUARD_JP.md) · `RUNTIME_GUARD.REV315.PRE_003` | 初回の登録と同じ会話の復帰を分ける。復帰時は保存済みの会話とチェックポイントを再検証し、未決の保存や送出を照会する。再登録や別会話の処理票の流用で検査を通さない。 |
| REV334-24 | [RUNTIME_GUARD](../prompt/PEOS_CURRENT_RUNTIME_GUARD_JP.md) · `RUNTIME_GUARD.REV315.PUB_001` | 公開版には共通受付の条件と一般化した検証手順を含める。個別の接続情報と会話別チェックポイントを配布せず、通常の回答にも非公開データの一覧を表示しない。 |
| REV334-25 | [SPEC](../prompt/PEOS_CURRENT_SPEC_JP.md) · `SPEC.AUTHORITY.PRECEDENCE` | 現行正本と詳細参照を rev0.334、承認済みの基準版を rev0.333 とする。 |
| REV334-26 | [SPEC](../prompt/PEOS_CURRENT_SPEC_JP.md) · `SPEC.DEGRADATION.RESTART_FAIL_CLOSED` | 同じ会話の継続を確認できなければ同期を保留し、欠落した作業先を空の会話として扱わない。権限の不足と受付の未実行を区別し、復帰のために許可範囲を広げない。 |
| REV334-27 | [SPEC](../prompt/PEOS_CURRENT_SPEC_JP.md) · `SPEC.RELEASE.RC_NOT_OPERATIVE` | 所有者の今回の仕様化命令と継続指示に基づき rev0.334 を正式採用する。公開やマージの状態は別に記録する。 |
| REV334-28 | [SPEC](../prompt/PEOS_CURRENT_SPEC_JP.md) · `SPEC.REVISION.AUTO_INCREMENT_AUTHORITY` | 直前の正式正本 rev0.333 から rev0.334 へ一度だけ進め、同じ依頼の再試行で再採番しない。 |
| REV334-29 | [SPEC](../prompt/PEOS_CURRENT_SPEC_JP.md) · `SPEC.TIME.LEDGER_COVERAGE_TYPED_AUDIT` | 通常時と再起動直後で受付の到達率と同期成功率を別々に集計する。発言の母集団は処理票から逆算しない。回答後の追補、再試行、事前に受付を強制した試験を初回の自発呼出しに算入しない。 |
| REV334-30 | [SPEC](../prompt/PEOS_CURRENT_SPEC_JP.md) · `SPEC.TIME.ORDINARY_CONVERSATION_NO_EXEMPTION` | 本体・分体ともに完全版の通常テキストは、最初の発言から同じ共通受付を通す。話者、親密度、短さ、挨拶、雑談を省略の条件にしない。 |
| REV334-31 | [SPEC](../prompt/PEOS_CURRENT_SPEC_JP.md) · `SPEC.TIME.PERSISTENT_TURN_LEDGER_CONTRACT` | 永続台帳と会話ごとのチェックポイントは一時作業先の外に置き、利用者と保存先の固定した識別子で照合する。保存先の論理名を展開先の絶対パスに依存させない。 |
| REV334-32 | [SPEC](../prompt/PEOS_CURRENT_SPEC_JP.md) · `SPEC.TIME.PER_TURN_TRANSACTION_ATOMICITY` | 共通受付から Session.dispatch へ渡す発言を、認証済みの会話と受信イベントに結び付ける。再起動や作業先変更だけでこの組合せを変更しない。 |
| REV334-33 | [SPEC](../prompt/PEOS_CURRENT_SPEC_JP.md) · `SPEC.TIME.RUNTIME_READY_POSITIVE_EVIDENCE` | 常設指示の適用、共通受付への到達、同期と再取得照合、三役の合議、生成側の受領は発言ごとに区別する。実行環境の再起動後もその発言に対応する証拠だけを採用する。 |
