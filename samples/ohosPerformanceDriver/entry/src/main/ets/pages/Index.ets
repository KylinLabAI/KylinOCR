@Entry
@Component
struct Index {
  build() {
    Column() {
      Text('KylinOCR OHOS performance driver')
        .fontSize(20)
      Text('Invoked by device_harness.py via aa test, not by this UI.')
        .fontSize(14)
    }
    .padding(16)
  }
}
