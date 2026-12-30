# rev0.336　五正本の変更記録

受入基底 rev0.335 の444規則中、31件を改訂しました。規則IDの追加、削除、担当文書の変更はいずれも0件です。[新旧の規則ごとの照合値](../admin/REV0.336_RULE_DELTA.json) と [要求対応表](../admin/REV0.336_REQUIREMENT_TRACEABILITY.json) で変更箇所を確認できます。

| 要求 | 担当文書 | 規則ID | 改訂内容 |
| --- | --- | --- | --- |
| REV336-01 | [DESIGNDOC](../prompt/PEOS_CURRENT_DESIGNDOC_JP.md) | `DESIGN.ACCEPTANCE.LIVE_EVIDENCE_LEDGER` | 通常再開、空の作業先への復元、移行直後、再配送について、実運用と再現試験を分ける。環境起動待ち、復元だけの所要時間、準備開始からの全体時間を混同しない。比較対象と試験条件を残し、廃止した処理の待ちを新方式に足さない。 |
| REV336-02 | [DESIGNDOC](../prompt/PEOS_CURRENT_DESIGNDOC_JP.md) | `DESIGN.PREPROCESS.EXTERNAL_ORCHESTRATOR_BOUNDARY` | 独立した準備と版照会は並行し、受付のために三役の起動完了を待たない。処理の出力は実行ごとに識別する。準備通知の到着や出力待ちの満了だけでは段階を進めず、同じ実行の結果を確認する。 |
| REV336-03 | [DESIGNDOC](../prompt/PEOS_CURRENT_DESIGNDOC_JP.md) | `DESIGN.PREPROCESS.VERSION_PINNED_TRANSACTION` | 統合方式のチェックポイントでは台帳本体を単一のgzipに集約する。展開後の長さと全バイト、各参照の照合値、対象の会話と発言、元の予約、基点の版を検査する。旧形式は形式を識別して検証し、既存の確定記録を書き換えない。 |
| REV336-04 | [DESIGNDOC](../prompt/PEOS_CURRENT_DESIGNDOC_JP.md) | `DESIGN.RUNTIME.BINDING_STATE_MACHINE` | 新規登録と復帰で保存方式を取り違えない。統合方式に移るときは直前の確定記録と台帳を照合し、旧方式に未決の操作があれば先にその結果を照会する。別票の欠落から方式を推定しない。 |
| REV336-05 | [DESIGNDOC](../prompt/PEOS_CURRENT_DESIGNDOC_JP.md) | `DESIGN.TIME.COVERAGE_AUDITOR` | 通常再開の統合方式で直接呼出しが8回となる例では、一覧照会4回、台帳とチェックポイントの保存各1回、独立再取得各1回を区別する。復帰時の追加取得、再照会、開発用の通信は別集計し、実数と合計を併記する。例の回数を合否基準や実測の代用にしない。 |
| REV336-06 | [DESIGNDOC](../prompt/PEOS_CURRENT_DESIGNDOC_JP.md) | `DESIGN.TIME.VERSIONED_APPEND_IDEMPOTENCY_MODEL` | 統合方式では会話、受付ID、依頼原文との対応、基点の版、次の連番を一つの予約に結び、台帳の版を条件に一度だけ追記する。確定済みの入力を再配送されても応答を再送しない。 |
| REV336-07 | [LOG_ANTHOLOGY](../prompt/PEOS_CURRENT_LOG_ANTHOLOGY_JP.md) | `FIXTURE.PREPROCESS.EIGHT_PASS_THEN_FAIL` | 合成例。台帳再取得後の出力が2.8秒の直前、境界、直後に届く場合を比較する。期限超過でも同じ実行にだけ問い合わせ、二重受付、二重書込み、応答の再送がないことを確かめる。 |
| REV336-08 | [LOG_ANTHOLOGY](../prompt/PEOS_CURRENT_LOG_ANTHOLOGY_JP.md) | `FIXTURE.PREPROCESS.TEN_CONSECUTIVE_PASS` | 合成例。短い到着確認の対象となる三つの単独入力に対し、前後の空白、引用符、開発依頼を付した入力を対照にする。単独入力に限って短文を準備し、どの場合も三役と生成側の受領、送出前検査を省かない。 |
| REV336-09 | [LOG_ANTHOLOGY](../prompt/PEOS_CURRENT_LOG_ANTHOLOGY_JP.md) | `FIXTURE.RESTORE.SOURCE_SYNC_ONLY_NO_REPLAY` | 合成例。未登録の会話で単独の起動指示を受けた場合と、登録済みの会話を空の作業先へ復元する場合を比べる。旧形式の未決票、圧縮物の破損、参照違い、処理途中の中断をそれぞれ与え、再登録や旧確定点からの再送を拒否する。 |
| REV336-10 | [LOG_ANTHOLOGY](../prompt/PEOS_CURRENT_LOG_ANTHOLOGY_JP.md) | `FIXTURE.TIME.LEDGER_A_TO_J` | 合成例。統合行の保存応答を失い、保存直後に中断して同じ受付IDと原文を再配送しても、追加追記はゼロ。同じIDで原文だけが異なるときや、更新前に別の書込みが先行したときは停止する。 |
| REV336-11 | [PAPER](../prompt/PEOS_CURRENT_PAPER_JP.md) | `PHILOSOPHY.PREPROCESS.NEAR_PASS_IS_FAIL` | 短くなった工程と、利用者が結果を受け取るまでの時間を区別する。部分的な短縮、単発の計測、模擬環境の結果から通常時の改善や端末への到達を断定しない。 |
| REV336-12 | [PAPER](../prompt/PEOS_CURRENT_PAPER_JP.md) | `PHILOSOPHY.RUNTIME.READ_IS_NOT_BIND` | 台帳への予約の統合は対応するホストが選択できる。公開版の規則や合成試験だけでは、既設ホストの選択や移行は成立しない。完了通知だけによる待機解除や再起動直後の旧複製利用は試作の範囲に留める。 |
| REV336-13 | [RUNTIME_GUARD](../prompt/PEOS_CURRENT_RUNTIME_GUARD_JP.md) | `RUNTIME.BINDING.POSITIVE_EVIDENCE_BOOT_GATE` | 登録機能を有効にした完全版では、本人と会話を認証し五正本を適用した上で、本人による現在の単独テキスト「PEOS起動」を未登録タブの登録と同期再開の指定として扱う。既存会話は再登録しない。引用、複合依頼、音声の記録依頼から登録を始めない。固定起動文を待たせず、起動自体では通常の台帳追記を行わない。 |
| REV336-14 | [RUNTIME_GUARD](../prompt/PEOS_CURRENT_RUNTIME_GUARD_JP.md) | `RUNTIME.LOG.HISTORICAL_TIME_FIELD_OMISSION` | 音声の通話開始分と字幕の相対時刻から秒単位の受付実測を作らない。通常テキストの受付観測と、前処理後に本文へ表示する時刻を別に保存する。 |
| REV336-15 | [RUNTIME_GUARD](../prompt/PEOS_CURRENT_RUNTIME_GUARD_JP.md) | `RUNTIME.LOG.SOURCE_GAP_NO_SUMMARY_SUBSTITUTION` | 送出記録だけで可視の最終応答を補完しない。同じ会話の後続資料に原文があり、処理票、台帳番号、発言ID、受付ID、送出用原文との対応を確認したときだけ追補する。原資料を維持し、追補前後の件数と差分を残す。 |
| REV336-16 | [RUNTIME_GUARD](../prompt/PEOS_CURRENT_RUNTIME_GUARD_JP.md) | `RUNTIME.MAGI.DELTA_ONLY` | 台帳保存と並行して下書きを用意しても、下書きだけで合議の所見や受領を代替しない。合流時に依頼や前提が変われば下書きを破棄し、現在の入力に対する三役の所見と生成側の受領を確認する。 |
| REV336-17 | [RUNTIME_GUARD](../prompt/PEOS_CURRENT_RUNTIME_GUARD_JP.md) | `RUNTIME.PREPROCESS.ENTRY_ATOMIC_CAPTURE_COMMIT` | 再起動後は検証済みの入口を一度呼び、ホストの取得、版とハッシュの検査、展開、共通受付までを同じ呼出しで進める。独立した準備だけを並行し、未検証のコードを実行しない。中断した発言には元の受付IDと原文を使い、旧入口と新入口に重ねて渡さない。 |
| REV336-18 | [RUNTIME_GUARD](../prompt/PEOS_CURRENT_RUNTIME_GUARD_JP.md) | `RUNTIME.PREPROCESS.NEW_FILE_ID_READBACK` | 統合方式でも台帳とチェックポイントは各保存後に独立して再取得する。チェックポイント内のgzip本体は展開上限、CRC、終端、余剰データを検査し、圧縮物と展開した内容の双方を全バイト照合する。参照先、長さ、照合値、原文、連番、予約のいずれかが一致しなければ確定しない。 |
| REV336-19 | [RUNTIME_GUARD](../prompt/PEOS_CURRENT_RUNTIME_GUARD_JP.md) | `RUNTIME.PREPROCESS.PRE_FINAL_BARRIER` | 到着確認の短文を先に用意できるのは、通常の単独入力が「とりあえず入力」「時間計測用入力」「確認用」のいずれかに完全一致する場合に限る。引用、割込み、追加指示、開発依頼、既存の下書きがある場合は対象外。短文も台帳照合、三役の合議、生成側受領、前処理末尾の採時、独立した送出前検査を経て確定する。 |
| REV336-20 | [RUNTIME_GUARD](../prompt/PEOS_CURRENT_RUNTIME_GUARD_JP.md) | `RUNTIME.TIME.LEDGER_IDEMPOTENT_VERSIONED_APPEND` | 統合方式の通常再開では、同一会話の予約を今回の発言とともに台帳行に含め、保存直前の版を照合して一度だけ条件付きで更新する。別票へ重ねて保存しない。保存応答の喪失や直後の中断では、元の処理を照会し、保存先と版、受付ID、依頼原文、連番、予約、確定点の一致を検査する。結果不明なら保留し、確定済みなら追記、再生成、再送をしない。 |
| REV336-21 | [RUNTIME_GUARD](../prompt/PEOS_CURRENT_RUNTIME_GUARD_JP.md) | `RUNTIME.TIME.PER_TURN_REARM` | 準備開始、共通受付、三役の合議開始、台帳の保存と独立再取得、所見の採用、生成側受領、外側での取得、本文提出、チェックポイントの保存・再取得・照合完了について、観測時刻と同じ単調時計での差を保存する。並行区間は和集合を取り、端末表示は観測できた場合だけ記録する。 |
| REV336-22 | [RUNTIME_GUARD](../prompt/PEOS_CURRENT_RUNTIME_GUARD_JP.md) | `RUNTIME_GUARD.REV315.PRE_001` | 統合方式の通常再開では、台帳再取得後の最初の出力待ちを2.8秒とし、早く届けば直ちに処理する。期限を過ぎたら同じ実行の出力だけを再照会する。受付、入力、書込み、確定済み応答を送り直さない。実行を特定できなければ保留する。 |
| REV336-23 | [RUNTIME_GUARD](../prompt/PEOS_CURRENT_RUNTIME_GUARD_JP.md) | `RUNTIME_GUARD.REV315.PRE_003` | 通常再開の統合方式では、登録済みの会話と保存先を照合し、前回確定点に対応する台帳の履歴とその後の差分を検証する。未決の行と旧形式の別票の扱いを分ける。旧形式からの移行時は対応する確定点を検証し、未決のまま切り替えない。 |
| REV336-24 | [RUNTIME_GUARD](../prompt/PEOS_CURRENT_RUNTIME_GUARD_JP.md) | `RUNTIME_GUARD.REV315.PUB_001` | 公開版での統合方式は選択条件、参照実装、合成試験を示す。個別ホストの登録内容や保管物を持ち込まず、利用先での導入や自動実行を宣言しない。 |
| REV336-25 | [SPEC](../prompt/PEOS_CURRENT_SPEC_JP.md) | `SPEC.AUTHORITY.PRECEDENCE` | 現行正本と詳細参照を rev0.336、承認済みの基準版を rev0.335 とする。 |
| REV336-26 | [SPEC](../prompt/PEOS_CURRENT_SPEC_JP.md) | `SPEC.DEGRADATION.RESTART_FAIL_CLOSED` | 復帰時に同じ受付IDで原文が異なる場合、保存版が競合する場合、必須の参照が欠けた場合は停止する。旧形式の保留票や確定記録は当時の版で照合し、現行の資料で欠落を補わない。 |
| REV336-27 | [SPEC](../prompt/PEOS_CURRENT_SPEC_JP.md) | `SPEC.RELEASE.RC_NOT_OPERATIVE` | 所有者の仕様化命令と継続指示に基づき rev0.336 を正式採用する。ホストへの導入、公開、マージは別に確認する。 |
| REV336-28 | [SPEC](../prompt/PEOS_CURRENT_SPEC_JP.md) | `SPEC.REVISION.AUTO_INCREMENT_AUTHORITY` | 直前の正式正本 rev0.335 から rev0.336 へ一度だけ進め、再開や再試行で重ねて採番しない。 |
| REV336-29 | [SPEC](../prompt/PEOS_CURRENT_SPEC_JP.md) | `SPEC.TIME.LEDGER_COVERAGE_TYPED_AUDIT` | 共通受付より前の準備開始から生成側の内部受領までを計測し、共通受付からの区間も残す。旧版の取得、版照会、保存、独立再取得、結果検知を分け、重なる待ちは一度だけ計上する。外側での結果取得、本文提出、確定点の最終照合、端末表示は別の時点として扱う。 |
| REV336-30 | [SPEC](../prompt/PEOS_CURRENT_SPEC_JP.md) | `SPEC.TIME.PERSISTENT_TURN_LEDGER_CONTRACT` | 台帳統合を明示的に選択し、条件付き更新と独立再取得を使えるホストでは、未決の予約と発言を台帳の同じ一行に記録する。通常再開で従来の別票は更新しない。予約を含む行だけでは応答の確定を示さない。 |
| REV336-31 | [SPEC](../prompt/PEOS_CURRENT_SPEC_JP.md) | `SPEC.TIME.PER_TURN_TRANSACTION_ATOMICITY` | 統合方式の一回の条件付き更新は台帳行とその予約に及ぶ。応答を検査して会話別チェックポイントを確定する操作は別に行う。両者の間で中断しても、保存済みの行を再追記しない。 |
