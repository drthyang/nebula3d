- **Tests: the percentile identity test no longer times out on a busy
  machine.** `percentileIdentity.test.ts` checks the percentile routine against
  the old one, bit for bit; the old routine sorted the whole array again for
  each of the 17 percentiles checked, so two tests on about 100 000 values ran
  past their 5 s limit while the whole suite loaded every core. The reference
  now sorts each input once and reads every percentile from that, checked
  against the old routine itself on every input; the routine under test is
  called as before. The two tests run 2 to 3 times faster and have a limit of
  their own (30 s), as the two-million-value one has.
