FROM golang:1.23-alpine AS builder

WORKDIR /src
COPY go.mod go.sum ./
RUN go mod download
COPY . .
RUN CGO_ENABLED=0 GOOS=linux go build -o /echo-api .

FROM alpine:3.21
RUN apk add --no-cache ca-certificates
COPY --from=builder /echo-api /echo-api
EXPOSE 8080
USER nobody
ENTRYPOINT ["/echo-api"]
