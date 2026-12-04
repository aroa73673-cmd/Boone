import CoreML
import PhotosUI
import SwiftUI
import UIKit

/// Result of a ball-position estimate. Coordinates are stored both normalised
/// (0…1 relative to the clean image) and in the source image's pixel space.
struct BallPrediction: Equatable {
    let normalized: CGPoint
    let pixel: CGPoint
    let sourceSize: CGSize
}

enum BallPredictorError: LocalizedError {
    case modelMissing
    case imageConversion
    case pixelBufferCreation
    case noOutput

    var errorDescription: String? {
        switch self {
        case .modelMissing:
            return "The BallNet Core ML model is not bundled in the app."
        case .imageConversion:
            return "Could not convert the selected photo."
        case .pixelBufferCreation:
            return "Could not create an image buffer for the model."
        case .noOutput:
            return "The model did not return coordinates."
        }
    }
}

@MainActor
final class BallPredictorViewModel: ObservableObject {
    @Published var image: UIImage?
    @Published var prediction: BallPrediction?
    @Published var errorMessage: String?
    @Published var isRunning = false
    @Published var inferenceMilliseconds: Double = 0

    static let inputSize = 160

    private let model: MLModel?

    nonisolated init() {
        model = Self.loadModel()
    }

    nonisolated private static func loadModel() -> MLModel? {
        guard let url = Bundle.main.url(forResource: "BallNet", withExtension: "mlmodelc") else {
            return nil
        }
        do {
            let configuration = MLModelConfiguration()
            configuration.computeUnits = .all
            return try MLModel(contentsOf: url, configuration: configuration)
        } catch {
            return nil
        }
    }

    /// Runs on the main actor; a 160×160 Core ML pass finishes in a few
    /// milliseconds, so the brief synchronous call keeps the UI code simple
    /// and avoids sending the non-Sendable MLModel across actors.
    func run(on selected: UIImage) {
        image = selected
        prediction = nil
        errorMessage = nil

        guard let model else {
            errorMessage = BallPredictorError.modelMissing.errorDescription
            return
        }

        isRunning = true
        defer { isRunning = false }

        do {
            let start = CFAbsoluteTimeGetCurrent()
            prediction = try Self.predict(selected, using: model)
            inferenceMilliseconds = (CFAbsoluteTimeGetCurrent() - start) * 1000
        } catch {
            errorMessage = error.localizedDescription
        }
    }

    private static func predict(_ image: UIImage, using model: MLModel) throws -> BallPrediction {
        let upright = normalizedOrientation(image)
        guard let cgImage = upright.cgImage else {
            throw BallPredictorError.imageConversion
        }

        let buffer = try pixelBuffer(from: cgImage, size: inputSize)
        let provider = try MLDictionaryFeatureProvider(dictionary: [
            "image": MLFeatureValue(pixelBuffer: buffer)
        ])
        let output = try model.prediction(from: provider)

        guard let array = output.featureValue(for: "coords")?.multiArrayValue,
              array.count >= 2 else {
            throw BallPredictorError.noOutput
        }

        let nx = array[0].doubleValue
        let ny = array[1].doubleValue
        let width = CGFloat(cgImage.width)
        let height = CGFloat(cgImage.height)

        return BallPrediction(
            normalized: CGPoint(x: nx, y: ny),
            pixel: CGPoint(x: nx * width, y: ny * height),
            sourceSize: CGSize(width: width, height: height)
        )
    }

    private static func normalizedOrientation(_ image: UIImage) -> UIImage {
        guard image.imageOrientation != .up else { return image }
        let format = UIGraphicsImageRendererFormat.default()
        format.scale = 1
        let renderer = UIGraphicsImageRenderer(size: image.size, format: format)
        return renderer.image { _ in
            image.draw(in: CGRect(origin: .zero, size: image.size))
        }
    }

    private static func pixelBuffer(from cgImage: CGImage, size: Int) throws -> CVPixelBuffer {
        var buffer: CVPixelBuffer?
        let attributes: [CFString: Any] = [
            kCVPixelBufferCGImageCompatibilityKey: true,
            kCVPixelBufferCGBitmapContextCompatibilityKey: true,
            kCVPixelBufferIOSurfacePropertiesKey: [:] as [String: Any]
        ]
        let status = CVPixelBufferCreate(
            kCFAllocatorDefault,
            size,
            size,
            kCVPixelFormatType_32BGRA,
            attributes as CFDictionary,
            &buffer
        )
        guard status == kCVReturnSuccess, let pixelBuffer = buffer else {
            throw BallPredictorError.pixelBufferCreation
        }

        CVPixelBufferLockBaseAddress(pixelBuffer, [])
        defer { CVPixelBufferUnlockBaseAddress(pixelBuffer, []) }

        guard let baseAddress = CVPixelBufferGetBaseAddress(pixelBuffer) else {
            throw BallPredictorError.imageConversion
        }

        let bitmapInfo = CGImageAlphaInfo.premultipliedFirst.rawValue
            | CGBitmapInfo.byteOrder32Little.rawValue
        guard let context = CGContext(
            data: baseAddress,
            width: size,
            height: size,
            bitsPerComponent: 8,
            bytesPerRow: CVPixelBufferGetBytesPerRow(pixelBuffer),
            space: CGColorSpaceCreateDeviceRGB(),
            bitmapInfo: bitmapInfo
        ) else {
            throw BallPredictorError.imageConversion
        }

        context.interpolationQuality = .high
        context.draw(cgImage, in: CGRect(x: 0, y: 0, width: size, height: size))
        return pixelBuffer
    }
}

struct BallPredictorView: View {
    @StateObject private var viewModel = BallPredictorViewModel()
    @State private var pickerItem: PhotosPickerItem?

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 16) {
                    PhotosPicker(selection: $pickerItem, matching: .images) {
                        Label("Choose Clean Court Photo", systemImage: "photo.badge.plus")
                            .frame(maxWidth: .infinity)
                    }
                    .buttonStyle(.borderedProminent)

                    if let image = viewModel.image {
                        predictionCanvas(image: image)
                    } else {
                        ContentUnavailableView(
                            "No photo selected",
                            systemImage: "figure.basketball",
                            description: Text("Pick a photo of the court with the ball erased. The model estimates where the ball was.")
                        )
                        .frame(minHeight: 240)
                    }

                    if let error = viewModel.errorMessage {
                        Label(error, systemImage: "exclamationmark.triangle")
                            .foregroundStyle(.red)
                            .font(.callout)
                    }

                    if let prediction = viewModel.prediction {
                        resultCard(prediction)
                    }

                    disclaimer
                }
                .padding()
            }
            .navigationTitle("Ball Position")
            .onChange(of: pickerItem) { _, item in
                guard let item else { return }
                Task { @MainActor in
                    if let data = try? await item.loadTransferable(type: Data.self),
                       let image = UIImage(data: data) {
                        viewModel.run(on: image)
                    }
                }
            }
        }
    }

    private func predictionCanvas(image: UIImage) -> some View {
        GeometryReader { proxy in
            let fitted = aspectFitRect(for: image.size, in: proxy.size)
            ZStack {
                Image(uiImage: image)
                    .resizable()
                    .scaledToFit()
                if let prediction = viewModel.prediction {
                    Crosshair()
                        .foregroundStyle(.orange)
                        .frame(width: 44, height: 44)
                        .position(
                            x: fitted.minX + prediction.normalized.x * fitted.width,
                            y: fitted.minY + prediction.normalized.y * fitted.height
                        )
                }
            }
        }
        .aspectRatio(image.size.width / max(image.size.height, 1), contentMode: .fit)
        .clipShape(RoundedRectangle(cornerRadius: 12))
        .overlay(
            RoundedRectangle(cornerRadius: 12)
                .strokeBorder(.quaternary, lineWidth: 1)
        )
    }

    private func resultCard(_ prediction: BallPrediction) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("Estimated ball centre")
                .font(.headline)
            HStack(spacing: 20) {
                metric("X", value: prediction.pixel.x)
                metric("Y", value: prediction.pixel.y)
            }
            Text(String(
                format: "Normalised: (%.3f, %.3f) · image %d×%d · %.1f ms",
                prediction.normalized.x,
                prediction.normalized.y,
                Int(prediction.sourceSize.width),
                Int(prediction.sourceSize.height),
                viewModel.inferenceMilliseconds
            ))
            .font(.caption)
            .foregroundStyle(.secondary)
        }
        .padding()
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(.thinMaterial, in: RoundedRectangle(cornerRadius: 12))
    }

    private func metric(_ label: String, value: CGFloat) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(label)
                .font(.caption)
                .foregroundStyle(.secondary)
            Text("\(Int(value.rounded())) px")
                .font(.title3.monospacedDigit())
        }
    }

    private var disclaimer: some View {
        Text("Trained on the BOTB958 court set. On 190 held-out photos (≈3015×2268), median error was ≈781 px, mean ≈830 px and 90th percentile ≈1566 px; a centre-guess baseline was ≈843 px median. Treat positions as approximate.")
            .font(.footnote)
            .foregroundStyle(.secondary)
    }

    private func aspectFitRect(for imageSize: CGSize, in bounds: CGSize) -> CGRect {
        guard imageSize.width > 0, imageSize.height > 0 else {
            return CGRect(origin: .zero, size: bounds)
        }
        let scale = min(bounds.width / imageSize.width, bounds.height / imageSize.height)
        let width = imageSize.width * scale
        let height = imageSize.height * scale
        return CGRect(
            x: (bounds.width - width) / 2,
            y: (bounds.height - height) / 2,
            width: width,
            height: height
        )
    }
}

private struct Crosshair: View {
    var body: some View {
        ZStack {
            Circle()
                .stroke(lineWidth: 2.5)
            Circle()
                .fill(.orange)
                .frame(width: 6, height: 6)
            Rectangle()
                .frame(width: 2.5, height: 18)
            Rectangle()
                .frame(width: 18, height: 2.5)
        }
    }
}

#Preview {
    BallPredictorView()
}
